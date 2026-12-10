"""The "Type: / Entry: / TPn: __ price / SL: __ price" signal layout.

Reported by a user, 2026-12-09: their channel posts

    #XAUUSD SIGNAL
    Type:  Sell
    Entry:       3777 / 3782
    TP1: __  3770
    ...
    SL: __   3890

and nothing in the app read it. Format B keys on "Direction", not "Type", and
every TP/SL pattern needs the number straight after the colon, so the "__" /
"__." filler defeated them. The message was not even signal-shaped by the
app's own test, so it never reached the Unrecognised queue either.

No MT5 order is placed, closed or modified anywhere in this file:
classify_and_parse only reads text and writes signal rows, and the REF
backfill's parse_stored_message is side-effect free.
"""
from __future__ import annotations

import asyncio
from unittest import mock

import pytest

from backend.src.services.positions.core_ref_signal_backfill import parse_stored_message
from backend.src.services.signals import scan_parse_classify as pc
from backend.src.services.signals.parser import validate_signal
from backend.src.services.signals.type_layout import (
    is_type_layout_signal, parse_type_layout_signal,
)
from backend.src.services.telegram import alerts as telegram_alerts

# Verbatim from the user's report, trailing spaces included.
USER_SIGNAL_1 = """#XAUUSD SIGNAL

Type:  Sell

Entry:       3777 / 3782

TP1: __  3770
TP2: __  3765
TP3: __. 3760
TP4: __. 3755

SL: __   3890

Trade with proper risk management."""

USER_SIGNAL_2 = """#XAUUSD SIGNAL

Type:  Sell

Entry:       3813 / 3818

TP1: __  3805
TP2: __  3800
TP3: __. 3790
TP4: __. 3785

SL: __   3830"""

BUY_SIGNAL = """#XAUUSD SIGNAL

Type: Buy

Entry: 3790 - 3785

TP1: __ 3795
TP2: __ 3800

SL: __ 3775"""


def _levels(p):
    return (p["direction"], p["entry_low"], p["entry_high"], p["stop_loss"],
            p["tp1"], p["tp2"], p["tp3"], p["tp4"], p["tp5"])


# ── The parser itself ────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    (USER_SIGNAL_1, ("SELL", 3777.0, 3782.0, 3890.0, 3770.0, 3765.0, 3760.0, 3755.0, None)),
    (USER_SIGNAL_2, ("SELL", 3813.0, 3818.0, 3830.0, 3805.0, 3800.0, 3790.0, 3785.0, None)),
    (BUY_SIGNAL, ("BUY", 3785.0, 3790.0, 3775.0, 3795.0, 3800.0, None, None, None)),
])
def test_the_reported_layout_parses_to_its_exact_levels(text, expected):
    assert is_type_layout_signal(text)
    parsed = parse_type_layout_signal(text)
    assert parsed is not None
    assert _levels(parsed) == expected


def test_the_parsed_signals_pass_the_same_validation_every_signal_faces():
    for text in (USER_SIGNAL_1, USER_SIGNAL_2, BUY_SIGNAL):
        p = parse_type_layout_signal(text)
        tps = [p[f"tp{i}"] for i in range(1, 9)]
        assert validate_signal(p["direction"], p["entry_low"], p["entry_high"],
                               p["stop_loss"], *tps) == []


def test_a_single_entry_price_is_a_zero_width_zone():
    text = "XAUUSD\nType: Sell\nEntry: 3777\nTP1: __ 3770\nSL: __ 3790"
    p = parse_type_layout_signal(text)
    assert (p["entry_low"], p["entry_high"]) == (3777.0, 3777.0)


def test_an_unnumbered_tp_is_not_read_as_an_ordinal_plus_price():
    # "TP 3770" must be 3770, never ordinal 3 with a price of 770.
    text = "XAUUSD\nType: Sell\nEntry: 3777 / 3782\nTP 3770\nTP 3765\nSL 3790"
    p = parse_type_layout_signal(text)
    assert (p["tp1"], p["tp2"]) == (3770.0, 3765.0)


def test_a_tp_with_no_price_is_skipped_not_misread():
    text = "XAUUSD\nType: Sell\nEntry: 3777 / 3782\nTP1: __ 3770\nTP2: open\nSL: __ 3790"
    p = parse_type_layout_signal(text)
    assert (p["tp1"], p["tp2"]) == (3770.0, None)


# ── What it must refuse ──────────────────────────────────────────────────────

def test_no_stop_loss_is_not_a_signal():
    text = USER_SIGNAL_1.replace("SL: __   3890", "")
    assert parse_type_layout_signal(text) is None


def test_no_take_profit_is_not_a_signal():
    text = "XAUUSD\nType: Sell\nEntry: 3777 / 3782\nSL: __ 3790"
    assert parse_type_layout_signal(text) is None


@pytest.mark.parametrize("header", ["#EURUSD SIGNAL", "#GBPJPY SIGNAL", "EUR/USD", "#US30 SIGNAL"])
def test_the_same_layout_for_another_instrument_is_refused(header):
    text = USER_SIGNAL_1.replace("#XAUUSD SIGNAL", header)
    assert parse_type_layout_signal(text) is None


@pytest.mark.parametrize("chatter", [
    "What type: sell or buy? Entry is up to you",
    "Type: Sell\nwaiting for the right entry",
    "Entry: 3777 / 3782\nTP1: 3770\nSL: 3790",   # no direction at all
    "",
])
def test_chatter_is_not_signal_shaped(chatter):
    assert not is_type_layout_signal(chatter)
    assert parse_type_layout_signal(chatter) is None


# ── Wired into the live pipeline and the REF backfill ────────────────────────

def _classify(text, parser_fmt):
    msg = {"id": "m1", "group_id": "g1", "text": text,
           "timestamp": "2026-12-09T10:00:00+00:00", "sender_name": "s"}
    queued: list[tuple] = []

    async def _ai(*a):
        return None

    async def _send(m, *a, **k):
        return None

    with mock.patch.object(telegram_alerts, "send_message", side_effect=_send):
        parsed = asyncio.run(pc.classify_and_parse(
            "m1", "g1", "TypeLayoutChannel", text, msg, parser_fmt, "", _ai,
            lambda *a: queued.append(a), {},
        ))
    return parsed, queued


@pytest.mark.parametrize("parser_fmt", ["format_ab", "gd2", "auto"])
@pytest.mark.parametrize("text", [USER_SIGNAL_1, USER_SIGNAL_2])
def test_the_live_pipeline_parses_it_on_any_channel(fresh_db, parser_fmt, text):
    parsed, queued = _classify(text, parser_fmt)
    assert parsed is not None
    assert _levels(parsed) == _levels(parse_type_layout_signal(text))
    assert queued == []


def test_an_unreadable_message_in_this_layout_reaches_the_unrecognised_queue(fresh_db):
    # Signal-shaped (Type + Entry) but unreadable as a signal OR as the first
    # half of a split one: must be queued for review, not silently dropped as
    # it was before. (Until 2026-12-10 this used a missing SL; that message is
    # now a legitimate partial, held for its follow-up -- see
    # test_type_layout_split_signal.py.)
    text = USER_SIGNAL_1.replace("#XAUUSD SIGNAL", "#EURUSD SIGNAL")
    parsed, queued = _classify(text, "auto")
    assert parsed is None
    assert len(queued) == 1


def test_a_missing_stop_loss_is_held_for_its_follow_up_not_dropped(fresh_db):
    from backend.src.db import database as db
    text = USER_SIGNAL_1.replace("SL: __   3890", "SL: tba")
    parsed, queued = _classify(text, "auto")
    assert parsed is None and queued == []
    with db.db() as conn:
        row = conn.execute("SELECT status, direction FROM vantage_tg_signals "
                           "WHERE tg_message_id='m1'").fetchone()
    assert tuple(row) == ("pending_followup", "SELL")


@pytest.mark.parametrize("text", [USER_SIGNAL_1, USER_SIGNAL_2])
def test_the_ref_backfill_reads_it_too(text):
    parsed = parse_stored_message(text, "auto", "")
    assert parsed is not None
    assert _levels(parsed) == _levels(parse_type_layout_signal(text))
