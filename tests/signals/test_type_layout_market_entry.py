"""The Type layout with "Entry: Now", and the two faults it exposed.

Reported live 2026-12-10 (TestGol, tg_id=641, demo account):

    #XAUUSD SIGNAL
    Type:  Sell
    Entry:       Now
    TP1:   3765
    TP2:    3760
    TP3: . 3755
    TP4: . 3750

Three things went wrong, and each is pinned here:

  * `TP3: . 3755` -- parser.py's level patterns captured `[\\d.,]+`, so the
    lone full stop was taken as the price and float('') raised. The message
    was skipped and retried about once a second, each time with a full
    traceback in the log;
  * with TP/SL in Second Message on, the follow-up check did not know a
    `Type:` line is a direction, so a complete signal could have been read
    as the levels for an unrelated entry held on the same channel;
  * `Entry: Now` was not read at all. It is a market entry: the entry is
    the live price when the message is processed (ask for a BUY, bid for a
    SELL), filled in by scan_messages, which holds the bridge.

No MT5 order is placed, closed or modified anywhere in this file: the
bridge is a stub that only answers get_tick, and the pipeline is stopped at
the recording step.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone
from unittest import mock

import pytest

from backend.src.db import database as db
from backend.src.runtime import TradingRuntime
from backend.src.services.signals import scan_messages as sm
from backend.src.services.signals import scan_parse_classify as pc
from backend.src.services.signals.market_entry import resolve_market_entry
from backend.src.services.signals.parser import parse_tp_sl_only
from backend.src.services.signals.type_layout import parse_type_layout_market_signal
from backend.src.services.telegram import alerts as telegram_alerts
from backend.src.utils.models import Tick

NOW_SIGNAL = """📡 СИГНАЛ [PSV]! Починаю обробку:

📡 СИГНАЛ [GSE]! Починаю обробку:

#XAUUSD SIGNAL

Type:  Sell

Entry:       Now

TP1:   3765
TP2:    3760
TP3: . 3755
TP4: . 3750

SL:   3790"""

ENTRY_ONLY = """#XAUUSD SIGNAL

Type:  Buy

Entry:       3700 / 3705"""

CHANNEL = "TestGol"
SECOND_MESSAGE_ON = {"lk_enable_second_message_tp_sl": 1,
                     "lk_second_message_match_window_sec": 120}


# ── 1. A stray full stop is not a price ──────────────────────────────────────

def test_a_stray_full_stop_before_a_price_is_read_through():
    levels = parse_tp_sl_only("TP1: 3765\nTP3: . 3755\nSL: . 3790")
    assert (levels["tp1"], levels["tp3"], levels["stop_loss"]) == (3765.0, 3755.0, 3790.0)


@pytest.mark.parametrize("text", [
    "TP1: .", "TP1 .", "TP1 - .", "SL: .", "SL .", "Stop loss: .",
    "TP1: 3765\nTP2: .\nSL: 3790",
])
def test_a_full_stop_on_its_own_never_raises(text):
    parse_tp_sl_only(text)   # used to raise ValueError from float('')


# ── 2. A Type-layout signal is never taken for a levels-only follow-up ───────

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


def test_a_type_layout_signal_does_not_complete_a_held_entry(fresh_db):
    held, _ = _classify(ENTRY_ONLY, "tg1", SECOND_MESSAGE_ON)
    assert held is None                              # BUY 3700-3705 is waiting

    parsed, _ = _classify(NOW_SIGNAL, "tg2", SECOND_MESSAGE_ON)
    assert parsed is not None and parsed["direction"] == "SELL"

    still_held, _ = _classify(ENTRY_ONLY, "tg1", SECOND_MESSAGE_ON)
    assert still_held is None, (
        "the SELL signal's levels were attached to the held BUY entry")


# ── 3. "Entry: Now" is a market entry ────────────────────────────────────────

def test_entry_now_parses_as_a_market_entry():
    p = parse_type_layout_market_signal(NOW_SIGNAL)
    assert p["direction"] == "SELL" and p["entry_at_market"] is True
    assert p["entry_low"] is None and p["entry_high"] is None
    assert p["stop_loss"] == 3790.0
    assert [p[f"tp{i}"] for i in range(1, 6)] == [3765.0, 3760.0, 3755.0, 3750.0, None]


@pytest.mark.parametrize("word", ["Now", "now", "Market", "Market Price", "Market now"])
def test_market_wordings(word):
    p = parse_type_layout_market_signal(NOW_SIGNAL.replace("Entry:       Now", f"Entry: {word}"))
    assert p is not None and p["entry_at_market"] is True


@pytest.mark.parametrize("text", [
    NOW_SIGNAL.replace("#XAUUSD", "#EURUSD"),                  # another instrument
    NOW_SIGNAL.replace("SL:   3790", ""),                      # no stop
    "\n".join(l for l in NOW_SIGNAL.splitlines() if not l.startswith("TP")),  # no target
    NOW_SIGNAL.replace("Entry:       Now", "Entry: 3777 / 3782"),  # a priced entry
    NOW_SIGNAL.replace("Entry:       Now", "Entry: Now or 3790"),  # not only "now"
    NOW_SIGNAL.replace("Type:  Sell", ""),                     # no direction
])
def test_market_parser_refuses(text):
    assert parse_type_layout_market_signal(text) is None


def test_the_pipeline_returns_the_market_entry(fresh_db):
    parsed, queued = _classify(NOW_SIGNAL, "tg9", {})
    assert queued == []
    assert parsed["entry_at_market"] is True and parsed["direction"] == "SELL"


def _tick(bid, ask):
    return Tick(bid=bid, ask=ask, mid=(bid + ask) / 2, spread=ask - bid,
                spread_points=(ask - bid) * 100, timestamp=0.0, source="test")


@pytest.mark.parametrize("direction,expected", [("SELL", 3780.0), ("BUY", 3780.4)])
def test_the_market_entry_is_the_live_price_for_its_side(direction, expected):
    bridge = mock.Mock()
    bridge.get_tick = mock.AsyncMock(return_value=_tick(3780.0, 3780.4))
    parsed = {"direction": direction, "entry_low": None, "entry_high": None,
              "entry_at_market": True, "stop_loss": 3790.0, "tp1": 3765.0}
    assert asyncio.run(resolve_market_entry(parsed, bridge)) is True
    assert parsed["entry_low"] == parsed["entry_high"] == expected
    assert "entry_at_market" not in parsed


def test_no_live_price_means_no_signal():
    bridge = mock.Mock()
    bridge.get_tick = mock.AsyncMock(return_value=None)
    parsed = {"direction": "SELL", "entry_low": None, "entry_high": None,
              "entry_at_market": True, "stop_loss": 3790.0, "tp1": 3765.0}
    assert asyncio.run(resolve_market_entry(parsed, bridge)) is False


def test_a_priced_signal_is_left_alone():
    bridge = mock.Mock()
    bridge.get_tick = mock.AsyncMock(side_effect=AssertionError("no tick needed"))
    parsed = {"direction": "SELL", "entry_low": 3777.0, "entry_high": 3782.0,
              "stop_loss": 3790.0, "tp1": 3765.0}
    assert asyncio.run(resolve_market_entry(parsed, bridge)) is True
    assert (parsed["entry_low"], parsed["entry_high"]) == (3777.0, 3782.0)


# ── Through scan_messages: the entry is filled before anything records it ───

class _FakeTgReader:
    def __init__(self, messages):
        self._messages = messages

    def get_buffer_messages(self, limit=100):
        return self._messages

    def get_active_group_slots(self):
        return {}

    def get_group_name(self, group_id):
        return CHANNEL


def _run_scan(text, tick, classify=None):
    db.save_channel_parser_config(CHANNEL, "auto", "", True, True, "test")
    db.update_risk_settings({"accept_tg_signals": 1})
    e = TradingRuntime.__new__(TradingRuntime)
    e._tg_reader = _FakeTgReader([{"id": "m1", "group_id": "g1", "text": text,
                                   "timestamp": datetime.now(timezone.utc).isoformat()}])
    e._cfg = {}
    e._bridge = mock.Mock()
    e._bridge.get_tick = mock.AsyncMock(return_value=tick)
    e._dpm_candles = None
    e._tg_off_warn_state = {}

    recorded = []

    async def _record(tg_id, group_id, channel_name, msg, parsed, *a, **k):
        recorded.append(dict(parsed))
        return False          # stop here: nothing past recording runs

    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(db, "should_generate_signals_here", return_value=True))
        stack.enter_context(mock.patch.object(sm, "_record_staleness_or_new_impl", _record))
        if classify is not None:
            stack.enter_context(mock.patch.object(sm, "_classify_and_parse_impl", classify))
        asyncio.run(e._scan_messages())
    return recorded


def test_scan_fills_the_market_entry_before_recording(fresh_db):
    recorded = _run_scan(NOW_SIGNAL, _tick(3780.0, 3780.4))
    assert len(recorded) == 1
    r = recorded[0]
    assert (r["direction"], r["entry_low"], r["entry_high"]) == ("SELL", 3780.0, 3780.0)
    assert (r["stop_loss"], r["tp1"]) == (3790.0, 3765.0)
    assert "entry_at_market" not in r


def test_scan_records_nothing_without_a_live_price(fresh_db):
    assert _run_scan(NOW_SIGNAL, None) == []


# ── A message that keeps failing is reported once, not every second ─────────

def test_a_failing_message_logs_its_traceback_once(fresh_db, caplog):
    async def _boom(*a, **k):
        raise ValueError("could not convert string to float: ''")

    caplog.set_level(logging.DEBUG, logger=sm.log.name)
    for _ in range(3):
        _run_scan("anything at all", _tick(3780.0, 3780.4), classify=_boom)
    errors = [r for r in caplog.records
              if r.levelno >= logging.ERROR and "Signal scan failed" in r.getMessage()]
    assert len(errors) == 1


def test_an_edited_message_that_still_fails_is_reported_again(fresh_db, caplog):
    async def _boom(*a, **k):
        raise ValueError("bad")

    caplog.set_level(logging.DEBUG, logger=sm.log.name)
    _run_scan("first text", _tick(3780.0, 3780.4), classify=_boom)
    _run_scan("edited text", _tick(3780.0, 3780.4), classify=_boom)
    errors = [r for r in caplog.records
              if r.levelno >= logging.ERROR and "Signal scan failed" in r.getMessage()]
    assert len(errors) == 2
