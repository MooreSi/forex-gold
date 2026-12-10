"""Entry guards from the 2026-12-10 review: four ways a Reversal Engine signal
is born or kept when its setup is already the break, not the bounce.

Every guard is an Expert Tunable whose default reproduces the shipped
behaviour, so each one is pinned twice: once that the default changes nothing,
once that moving the dial actually reaches the engine.

Nothing here reaches a broker: the engine runs with a fake bridge that only
serves a tick, and no order call exists on any path exercised.
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

from backend.src.services.reversal_engine import entry_guards as g
from backend.src.services.reversal_engine import reversal_engine_service as svc
from backend.src.services.reversal_engine.reversal_engine_service import ReversalEngine
from backend.src.services.risk import expert_params as ep


def _level(score, ltype="round_5"):
    return {"score": score, "type": ltype, "price": 2450.0}


# ── the H1 bias and round levels ─────────────────────────────────────────

class TestRoundLevelsAndTheBias:
    def test_by_default_a_round_level_scoring_0_9_may_fade_the_bias(self, fresh_db):
        assert g.bias_blocks("bullish", "SELL", _level(0.9)) is False

    def test_by_default_a_level_under_0_75_is_still_refused_against_the_bias(self, fresh_db):
        assert g.bias_blocks("bullish", "SELL", _level(0.7)) is True

    def test_with_the_bias_nothing_is_refused(self, fresh_db):
        ep.set_params({"re_round_bias_bypass": 0})
        assert g.bias_blocks("bullish", "BUY", _level(0.9)) is False

    def test_bypass_off_refuses_a_round_level_against_the_bias(self, fresh_db):
        ep.set_params({"re_round_bias_bypass": 0})
        assert g.bias_blocks("bullish", "SELL", _level(0.95, "round_10")) is True
        assert g.bias_blocks("bearish", "BUY", _level(0.95, "round_5")) is True

    def test_bypass_off_leaves_other_high_scoring_levels_alone(self, fresh_db):
        ep.set_params({"re_round_bias_bypass": 0})
        assert g.bias_blocks("bullish", "SELL", _level(0.9, "swing_high")) is False

    def test_neutral_bias_never_refuses(self, fresh_db):
        ep.set_params({"re_round_bias_bypass": 0})
        assert g.bias_blocks("neutral", "SELL", _level(0.9)) is False

    def test_the_cycle_asks_the_guard_rather_than_its_own_inline_rule(self):
        src = inspect.getsource(svc.ReversalEngine._run_cycle)
        assert "entry_guards.bias_blocks(htf, direction, level)" in src
        assert 'level["score"] < 0.75' not in src


# ── stacking ─────────────────────────────────────────────────────────────

@pytest.fixture
def engine(fresh_db, fresh_re_db):
    return ReversalEngine(bridge=None)


class TestStacking:
    def test_the_default_distance_is_still_three_points(self, fresh_db):
        assert g.stack_guard_pts() == 3.0

    def test_by_default_a_round_level_five_points_away_is_not_blocked(self, engine, fresh_re_db):
        fresh_re_db.create_signal({"direction": "BUY", "signal_ref": "s1", "level_price": 2450.0})
        assert engine._already_open("BUY", 2445.0) is False

    def test_the_dial_reaches_the_engine(self, engine, fresh_re_db):
        fresh_re_db.create_signal({"direction": "BUY", "signal_ref": "s1", "level_price": 2450.0})
        ep.set_params({"re_stack_guard_pts": 5.5})
        assert engine._already_open("BUY", 2445.0) is True
        assert engine._already_open("SELL", 2445.0) is False
        assert engine._already_open("BUY", 2440.0) is False


# ── a signal born inside its zone ────────────────────────────────────────

class TestBornInZone:
    SIG = {"entry_low": 2449.0, "entry_high": 2452.0, "direction": "BUY"}

    def test_inside_and_outside(self):
        assert g.born_in_zone(self.SIG, 2451.0) is True
        assert g.born_in_zone(self.SIG, 2453.0) is False

    def test_a_missing_zone_is_not_evidence(self):
        assert g.born_in_zone({}, 2451.0) is False

    def test_off_by_default(self, fresh_db):
        assert g.skip_born_in_zone() is False

    def test_the_dial_reads_through(self, fresh_db):
        ep.set_params({"re_skip_born_in_zone": 1})
        assert g.skip_born_in_zone() is True

    def test_the_cycle_consults_it_before_creating_the_signal(self):
        src = inspect.getsource(svc.ReversalEngine._run_cycle)
        guard = src.index("entry_guards.born_in_zone(sig_data, price)")
        assert guard < src.index("re_db.create_signal(sig_data)")


# ── a pending signal whose level broke ───────────────────────────────────

class _Bridge:
    def __init__(self, mid):
        self._mid = mid

    async def get_tick(self, *a, **k):
        return SimpleNamespace(bid=self._mid, ask=self._mid, mid=self._mid, spread=0.0)


def _pending(repo, **extra):
    row = {"direction": "BUY", "signal_ref": "RE-T1", "level_price": 2450.0,
           "entry_low": 2449.0, "entry_high": 2452.0}
    row.update(extra)
    return repo.create_signal(row)


def _status(repo, sig_id):
    return next(s["status"] for s in repo.get_all_signals(limit=50) if s["id"] == sig_id)


class TestBrokenLevelCancelsAPendingSignal:
    def test_level_broken_reads_the_far_side_of_the_zone(self):
        buy = {"direction": "BUY", "entry_low": 2449.0, "entry_high": 2452.0}
        sell = {"direction": "SELL", "entry_low": 2448.0, "entry_high": 2451.0}
        assert g.level_broken(buy, 2448.9) is True
        assert g.level_broken(buy, 2449.0) is False
        assert g.level_broken(sell, 2451.1) is True
        assert g.level_broken(sell, 2451.0) is False

    def test_by_default_a_broken_pending_signal_stays_pending(self, fresh_db, fresh_re_db):
        sig_id = _pending(fresh_re_db)
        eng = ReversalEngine(bridge=_Bridge(2440.0))
        asyncio.run(eng._check_outcomes())
        assert _status(fresh_re_db, sig_id) == "pending"

    def test_switched_on_it_is_expired(self, fresh_db, fresh_re_db):
        ep.set_params({"re_cancel_broken_pending": 1})
        sig_id = _pending(fresh_re_db)
        eng = ReversalEngine(bridge=_Bridge(2440.0))
        asyncio.run(eng._check_outcomes())
        assert _status(fresh_re_db, sig_id) == "expired"

    def test_switched_on_an_intact_level_stays_pending(self, fresh_db, fresh_re_db):
        ep.set_params({"re_cancel_broken_pending": 1})
        sig_id = _pending(fresh_re_db)
        eng = ReversalEngine(bridge=_Bridge(2455.0))
        asyncio.run(eng._check_outcomes())
        assert _status(fresh_re_db, sig_id) == "pending"

    def test_never_when_broker_legs_were_staged_at_creation(self, fresh_db, fresh_re_db):
        """Expiring the row would leave resting orders with nothing tracking them."""
        ep.set_params({"re_cancel_broken_pending": 1})
        sig_id = _pending(fresh_re_db, vantage_signal_id="v-123")
        eng = ReversalEngine(bridge=_Bridge(2440.0))
        asyncio.run(eng._check_outcomes())
        assert _status(fresh_re_db, sig_id) == "pending"


# ── failing safe ─────────────────────────────────────────────────────────

def test_an_unreadable_catalogue_falls_back_to_the_shipped_behaviour(monkeypatch):
    def boom(_key):
        raise RuntimeError("db closed")
    monkeypatch.setattr(ep, "get", boom)
    assert g.round_bias_bypass_allowed() is True
    assert g.stack_guard_pts() == 3.0
    assert g.skip_born_in_zone() is False
    assert g.cancel_broken_pending() is False


# ── what the shadow variant reads ────────────────────────────────────────

class TestStructuralRefusals:
    BASE = {"signal_ref": "RE-A", "direction": "BUY", "level_type": "swing_low",
            "htf_bias": "bullish", "level_price": 2450.0,
            "entry_low": 2449.0, "entry_high": 2452.0, "price_at_signal": 2456.0}

    def test_a_clean_signal_has_none(self):
        assert g.structural_refusals(self.BASE, []) == []

    def test_each_guard_names_itself(self):
        sig = dict(self.BASE, level_type="round_5", htf_bias="bearish",
                   price_at_signal=2451.0)
        others = [{"signal_ref": "RE-B", "direction": "BUY", "level_price": 2455.0}]
        assert g.structural_refusals(sig, others) == [
            "round level against bias", "born inside its zone",
            "stacked on an open signal"]

    def test_the_signal_does_not_stack_on_itself(self):
        assert g.structural_refusals(self.BASE, [dict(self.BASE)]) == []
