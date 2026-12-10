"""The shadow log measures what it claims to, or records nothing.

2026-11-17 and 2026-12-10 reviews: the "trigger confirmed" variant took
2,236 of 2,236 signals, identical to "no filter", because the live path fed it
`_trigger_reason is None` and that is always true while the owner's entry
trigger is off. A challenger that cannot refuse is a row of numbers that reads
as a finding and measures nothing.

Two new challengers come from the same review: "structural guards" (the
creation-time entry guards switched on) and "sweep reclaimed" (the level was
swept and reclaimed on M1 before the fill).

Nothing here reaches a broker: the only bridge is a fake that serves candles.
"""
from __future__ import annotations

import asyncio
import inspect
import os
import tempfile

import pytest

from backend.src.services.reversal_engine import reversal_engine_live_execute as ex
from backend.src.services.reversal_engine import reversal_engine_repo as repo
from backend.src.services.reversal_engine import shadow
from tests.conftest import remove_db_file


@pytest.fixture
def re_repo():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    repo.init(path)
    yield repo
    repo.close_db()
    remove_db_file(path)


def _ctx(**kw):
    base = {"ml_prob": 0.5, "meta_prob": None, "trigger_passed": None,
            "liquidity_blocked": False, "structural_refusals": [],
            "sweep_reclaimed": None}
    base.update(kw)
    return base


def _calls(ref):
    return {d["variant"]: bool(d["would_take"]) for d in shadow.decisions_for(ref)}


class TestAnUnmeasuredTriggerIsNotRecordedAsATake:
    def test_no_trigger_row_when_the_owner_gate_did_not_run(self, re_repo):
        shadow.record_all("RE-1", _ctx(trigger_passed=None))
        assert "trigger confirmed" not in _calls("RE-1")

    def test_a_trigger_that_ran_is_still_recorded(self, re_repo):
        shadow.record_all("RE-2", _ctx(trigger_passed=False))
        assert _calls("RE-2")["trigger confirmed"] is False

    def test_the_live_path_marks_the_trigger_unmeasured_when_the_gate_is_off(self):
        src = inspect.getsource(ex)
        assert '"trigger_passed": _trigger_reason is None,' not in src
        assert "entry_trigger_config(rs) is not None" in src


class TestStructuralGuardsVariant:
    def test_it_is_a_live_variant(self):
        assert "structural guards" in {v.name for v in shadow.DEFAULT_VARIANTS}

    def test_it_refuses_and_names_every_guard(self):
        v = next(v for v in shadow.DEFAULT_VARIANTS if v.name == "structural guards")
        take, why = shadow.decide(v, _ctx(structural_refusals=["born inside its zone",
                                                              "stacked on an open signal"]))
        assert take is False
        assert "born inside its zone" in why and "stacked on an open signal" in why

    def test_it_takes_a_clean_signal(self):
        v = next(v for v in shadow.DEFAULT_VARIANTS if v.name == "structural guards")
        assert shadow.decide(v, _ctx())[0] is True

    def test_the_live_path_feeds_it(self):
        assert "entry_guards.structural_refusals(" in inspect.getsource(ex)


class _CandleBridge:
    def __init__(self, candles):
        self.candles = candles
        self.asked = []

    async def get_candles(self, tf, n):
        self.asked.append((tf, n))
        return self.candles


def _bar(h, l, c):
    return {"high": h, "low": l, "close": c, "open": c}


class TestSweepReclaimedVariant:
    def test_it_is_a_live_variant(self, re_repo):
        assert "sweep reclaimed" in {v.name for v in shadow.ALL_VARIANTS}
        assert "sweep reclaimed" in {r["variant"] for r in shadow.report()}

    def test_not_recorded_with_the_others_until_measured(self, re_repo):
        shadow.record_all("RE-3", _ctx())
        assert "sweep reclaimed" not in _calls("RE-3")
        assert "structural guards" in _calls("RE-3")

    def _engine(self, candles):
        eng = ex._LiveExecuteMixin.__new__(ex._LiveExecuteMixin)
        eng._bridge = _CandleBridge(candles)
        return eng

    def test_a_swept_and_reclaimed_buy_level_is_a_take(self, re_repo):
        # Low dips under 2450 then a close back above it; last bar is forming.
        bars = [_bar(2456, 2453, 2454), _bar(2454, 2449.2, 2450.6),
                _bar(2452, 2450.5, 2451.5), _bar(2452, 2451, 2451.2)]
        eng = self._engine(bars)
        asyncio.run(eng._shadow_sweep({"signal_ref": "RE-4", "direction": "BUY",
                                       "level_price": 2450.0}))
        assert _calls("RE-4") == {"sweep reclaimed": True}

    def test_a_level_never_swept_is_a_skip(self, re_repo):
        bars = [_bar(2456, 2453, 2454), _bar(2454, 2451, 2452), _bar(2453, 2451, 2452)]
        eng = self._engine(bars)
        asyncio.run(eng._shadow_sweep({"signal_ref": "RE-5", "direction": "BUY",
                                       "level_price": 2450.0}))
        assert _calls("RE-5") == {"sweep reclaimed": False}

    def test_the_forming_bar_is_not_read(self, re_repo):
        """A sweep only in the still-forming bar has not happened yet."""
        bars = [_bar(2456, 2453, 2454), _bar(2454, 2451, 2452), _bar(2452, 2449, 2451)]
        eng = self._engine(bars)
        asyncio.run(eng._shadow_sweep({"signal_ref": "RE-6", "direction": "BUY",
                                       "level_price": 2450.0}))
        assert _calls("RE-6") == {"sweep reclaimed": False}

    def test_no_candles_records_nothing(self, re_repo):
        eng = self._engine([])
        asyncio.run(eng._shadow_sweep({"signal_ref": "RE-7", "direction": "BUY",
                                       "level_price": 2450.0}))
        assert _calls("RE-7") == {}

    def test_a_bridge_failure_never_raises(self, re_repo):
        class Boom:
            async def get_candles(self, *a):
                raise RuntimeError("bridge down")
        eng = ex._LiveExecuteMixin.__new__(ex._LiveExecuteMixin)
        eng._bridge = Boom()
        asyncio.run(eng._shadow_sweep({"signal_ref": "RE-8", "direction": "BUY",
                                       "level_price": 2450.0}))
        assert _calls("RE-8") == {}

    def test_the_live_path_schedules_it_without_awaiting_it(self):
        """Awaited, its bridge call would sit in front of the order."""
        src = inspect.getsource(ex)
        assert "ensure_future(self._shadow_sweep(sig))" in src
        assert "await self._shadow_sweep" not in src
