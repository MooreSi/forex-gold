"""The Type layout split across two messages, or completed by an edit.

Some channels post the direction and entry first and the levels moments
later -- either as a second message or by editing the first one:

    #XAUUSD SIGNAL           then     TP1: __  3770
    Type:  Sell                       TP2: __  3765
    Entry: 3777 / 3782                SL: __   3890

Before this, the first half was not recognised as a partial by any parser, so
nothing held it; and the second half was not recognised as a follow-up either,
because every TP/SL pattern in parser.py needs the price straight after the
colon. Both halves vanished.

Three paths complete a split signal and each is pinned here:
  * TP/SL in Second Message (Logic Keywords switch): the bare entry is held,
    a separate levels-only message completes it;
  * with that switch off, the bare entry is recorded as `pending_followup`
    and a Telegram edit that adds the levels promotes it;
  * the standby node's display parser, which must read the same shapes.

No MT5 order is placed, closed or modified anywhere in this file.
"""
from __future__ import annotations

import asyncio
import time
from unittest import mock

import pytest

from backend.src.db import database as db
from backend.src.services.signals import scan_edit_reparse as ser
from backend.src.services.signals import scan_parse_classify as pc
from backend.src.services.signals.standby_record import parse_for_display
from backend.src.services.signals.type_layout import (
    parse_type_layout_followup, parse_type_layout_partial,
)
from backend.src.services.telegram import alerts as telegram_alerts

ENTRY_ONLY = """#XAUUSD SIGNAL

Type:  Sell

Entry:       3777 / 3782"""

LEVELS_ONLY = """TP1: __  3770
TP2: __  3765
TP3: __. 3760
TP4: __. 3755

SL: __   3890"""

FULL = ENTRY_ONLY + "\n\n" + LEVELS_ONLY

CHANNEL = "TypeLayoutChannel"
SECOND_MESSAGE_ON = {"lk_enable_second_message_tp_sl": 1,
                     "lk_second_message_match_window_sec": 120}


# ── The two halves on their own ──────────────────────────────────────────────

def test_the_entry_half_is_a_partial():
    p = parse_type_layout_partial(ENTRY_ONLY)
    assert (p["direction"], p["entry_low"], p["entry_high"]) == ("SELL", 3777.0, 3782.0)
    assert p["stop_loss"] is None and p["tp1"] is None


def test_a_partial_keeps_a_stop_loss_it_did_state():
    # Executing a held signal bare must never throw away a stop it was given.
    p = parse_type_layout_partial(ENTRY_ONLY + "\nSL: __ 3890")
    assert p["stop_loss"] == 3890.0 and p["tp1"] is None


def test_a_complete_signal_is_not_a_partial():
    assert parse_type_layout_partial(FULL) is None


def test_a_partial_for_another_instrument_is_refused():
    assert parse_type_layout_partial(ENTRY_ONLY.replace("#XAUUSD", "#EURUSD")) is None


def test_the_levels_half_is_a_follow_up():
    f = parse_type_layout_followup(LEVELS_ONLY)
    assert f["stop_loss"] == 3890.0
    assert [f[f"tp{i}"] for i in range(1, 6)] == [3770.0, 3765.0, 3760.0, 3755.0, None]


@pytest.mark.parametrize("text", [
    FULL,                                         # names a direction
    "Entry: 3777 / 3782\n" + LEVELS_ONLY,         # names an entry
    "XAU USD SELL NOW\nTP1 4145\nSL 4160",        # another layout's direction
    "#EURUSD\n" + LEVELS_ONLY,                    # another instrument
    "good morning traders",                       # no levels at all
])
def test_a_follow_up_refuses_anything_that_is_not_levels_only(text):
    assert parse_type_layout_followup(text) is None


# ── Second message, through the live pipeline ────────────────────────────────

def _classify(text, tg_id, rs):
    msg = {"id": tg_id, "group_id": "g1", "text": text,
           "timestamp": "2026-12-10T10:00:00+00:00", "sender_name": "s"}
    queued: list[tuple] = []

    async def _ai(*a):
        return None

    async def _send(m, *a, **k):
        return None

    with mock.patch.object(telegram_alerts, "send_message", side_effect=_send):
        parsed = asyncio.run(pc.classify_and_parse(
            tg_id, "g1", CHANNEL, text, msg, "auto", "", _ai,
            lambda *a: queued.append(a), rs,
        ))
    return parsed, queued


def test_a_second_message_completes_the_held_entry(fresh_db):
    first, queued = _classify(ENTRY_ONLY, "tg1", SECOND_MESSAGE_ON)
    assert first is None and queued == []          # held, not executed

    second, queued = _classify(LEVELS_ONLY, "tg2", SECOND_MESSAGE_ON)
    assert second is None and queued == []         # consumed by the hold

    merged, _ = _classify(ENTRY_ONLY, "tg1", SECOND_MESSAGE_ON)   # next re-scan
    assert merged is not None
    assert (merged["direction"], merged["entry_low"], merged["entry_high"],
            merged["stop_loss"], merged["tp1"], merged["tp4"]) == (
        "SELL", 3777.0, 3782.0, 3890.0, 3770.0, 3755.0)


# ── Edit completion, with the second-message switch off ──────────────────────

def _tg_row(tg_id):
    with db.db() as conn:
        return db.row_to_dict(conn.execute(
            "SELECT * FROM vantage_tg_signals WHERE tg_message_id=?", (tg_id,)).fetchone())


@pytest.mark.parametrize("parser_fmt", ["auto", "format_ab", "gd2"])
def test_an_edit_adding_the_levels_promotes_the_pending_entry(fresh_db, parser_fmt):
    first, queued = _classify(ENTRY_ONLY, "tg1", {})
    assert first is None and queued == []
    row = _tg_row("tg1")
    assert row["status"] == "pending_followup"
    assert (row["direction"], row["entry_low"], row["entry_high"]) == ("SELL", 3777.0, 3782.0)

    async def _ai(*a):
        return None

    async def _followup(*a):
        return False

    async def _close(*a):
        raise AssertionError("an edit completing a pending entry must close nothing")

    existing = {"id": row["id"], "direction": row["direction"], "status": row["status"],
                "raw_text": row["raw_text"], "entry_low": row["entry_low"]}
    with mock.patch.object(telegram_alerts, "send_message", side_effect=lambda *a, **k: None):
        result = asyncio.run(ser.handle_signal_edit(
            "tg1", "g1", CHANNEL, FULL, parser_fmt, existing, _ai, _followup, _close,
        ))
    assert result is not None
    assert (result["stop_loss"], result["tp1"]) == (3890.0, 3770.0)
    assert _tg_row("tg1")["status"] == "new"


# ── The standby node reads the same shapes ───────────────────────────────────

def test_the_standby_node_reads_the_full_signal_and_the_partial(fresh_db):
    full = parse_for_display(FULL, CHANNEL, "")
    assert (full["direction"], full["stop_loss"], full["tp1"]) == ("SELL", 3890.0, 3770.0)
    partial = parse_for_display(ENTRY_ONLY, CHANNEL, "")
    assert (partial["direction"], partial["entry_low"]) == ("SELL", 3777.0)
