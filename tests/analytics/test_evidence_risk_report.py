"""Adaptive risk, the scoreboard and the report (docs/todo/032).

The report reads the Analysis table's own closed trades and answers two
things: what each book would be sized at now, and what the rule would have
been worth, split into "traded smaller" (not skill) and "cut in the right
places" (skill).

Read-only. The engine is a stand-in and the trade table is a canned list:
nothing here reaches a broker or a database.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.src.services.analytics import evidence_risk_report as rep
from backend.src.services.risk import evidence_risk as er

DAY = 86_400.0
# 2026-12-31 00:00:00 as the trade table stamps it.
FROZEN_TS = 1798675200.0


def _row(i, r, *, source="Reversal Engine", strategy="Template: A", start=1_790_000_000.0,
         step=3_600.0):
    open_ts = start + i * step
    return {"ticket": i, "source": source, "strategy": strategy, "open_ts": open_ts,
            "close_ts": open_ts + 600.0, "rr": r, "pnl": r * 10.0, "session": "asian",
            "day": "x"}


# ── scoreboard arithmetic ────────────────────────────────────────────────────

class TestScoreboard:
    def test_a_hand_worked_set(self):
        # (day, multiplier, R)
        scored = [("d1", 1.0, 2.0), ("d1", 0.5, -1.0), ("d2", 0.25, -1.0), ("d2", 0.5, 1.0)]
        s = rep.scoreboard(scored)
        assert s["n"] == 4
        assert s["as_traded_r"] == pytest.approx(1.0)                 # A
        assert s["allocator_r"] == pytest.approx(2.0 - 0.5 - 0.25 + 0.5)   # B = 1.75
        assert s["mean_multiplier"] == pytest.approx(0.5625)
        assert s["flat_r"] == pytest.approx(0.5625)                   # C = 0.5625 * A
        assert s["size_only_r"] == pytest.approx(0.5625 - 1.0)        # C - A
        assert s["skill_r"] == pytest.approx(1.75 - 0.5625)           # B - C
        assert s["pf_as_traded"] == pytest.approx(3.0 / 2.0)
        assert s["pf_allocator"] == pytest.approx(2.5 / 0.75)

    def test_cutting_everything_equally_is_no_skill(self):
        # The control: a constant multiplier is "trade smaller" and nothing else.
        scored = [(f"d{i % 7}", 0.5, (-1.0 if i % 3 else 1.4)) for i in range(300)]
        s = rep.scoreboard(scored)
        assert s["skill_r"] == pytest.approx(0.0, abs=1e-9)
        assert s["skill_ci"][0] == pytest.approx(0.0, abs=1e-9)
        assert s["skill_ci"][1] == pytest.approx(0.0, abs=1e-9)
        assert s["size_only_r"] == pytest.approx(-0.5 * s["as_traded_r"])
        assert s["verdict"] == "fail"

    def test_too_few_trades_is_not_a_verdict(self):
        scored = [(f"d{i}", 1.0 if i % 2 else 0.25, 1.0 if i % 2 else -1.0) for i in range(199)]
        assert rep.scoreboard(scored)["verdict"] == "insufficient"

    def test_real_selection_in_both_halves_passes(self):
        # Full size on every winner, quarter size on every loser, every day.
        scored = [(f"d{i // 4}", 1.0 if i % 2 else 0.25, 1.0 if i % 2 else -1.0)
                  for i in range(400)]
        s = rep.scoreboard(scored)
        assert s["skill_r"] > 0
        assert s["skill_ci"][0] > 0
        assert s["halves"][0] > 0 and s["halves"][1] > 0
        assert s["verdict"] == "pass"

    def test_selection_that_only_worked_in_one_half_fails(self):
        # Control for the test above: same second half, first half inverted.
        good = [(f"d{i // 4}", 1.0 if i % 2 else 0.25, 1.0 if i % 2 else -1.0)
                for i in range(200, 400)]
        bad = [(f"d{i // 4}", 0.25 if i % 2 else 1.0, 1.0 if i % 2 else -1.0)
               for i in range(100)]
        s = rep.scoreboard(bad + good)
        assert s["halves"][0] < 0 < s["halves"][1]
        assert s["verdict"] == "fail"

    def test_the_same_trades_give_the_same_interval(self):
        scored = [(f"d{i // 5}", 1.0 if i % 3 else 0.5, ((i * 7) % 5 - 2) / 2.0)
                  for i in range(300)]
        assert rep.scoreboard(scored)["skill_ci"] == rep.scoreboard(scored)["skill_ci"]

    def test_no_trades_is_an_empty_board_not_a_crash(self):
        s = rep.scoreboard([])
        assert (s["n"], s["verdict"]) == (0, "insufficient")
        assert s["as_traded_r"] == 0.0


# ── build: rows in, report out ───────────────────────────────────────────────

class TestBuild:
    def test_each_book_shows_what_its_next_trade_would_get(self):
        rows = [_row(i, 1.0 if i % 2 else 0.9) for i in range(25)]
        rows += [_row(100 + i, -1.0 if i % 2 else -0.9, source="Gold Channel") for i in range(25)]
        rows += [_row(200 + i, 0.5, source="New Channel") for i in range(3)]
        out = rep.build(rows, now_ts=2_000_000_000.0)
        books = {(b["source"], b["strategy"]): b for b in out["books"]}
        assert books[("Reversal Engine", "Template: A")]["tier"] == "proven"
        assert books[("Reversal Engine", "Template: A")]["multiplier"] == 1.0
        assert books[("Gold Channel", "Template: A")]["multiplier"] == 0.25
        assert books[("New Channel", "Template: A")]["tier"] == "unproven"
        assert books[("New Channel", "Template: A")]["trades"] == 3

    def test_the_policy_shown_is_the_one_in_force(self):
        out = rep.build([], now_ts=0.0)
        assert out["policy"] == {"window": er.WINDOW, "min_trades": er.MIN_TRADES,
                                 "t_bar": er.T_BAR, "proven": er.PROVEN,
                                 "unproven": er.UNPROVEN, "failing": er.FAILING}
        assert out["frozen_on"] == er.FROZEN_ON

    def test_a_row_with_no_r_is_counted_apart_and_not_scored(self):
        rows = [_row(i, 1.0) for i in range(5)] + [dict(_row(9, 0.0), rr=None)]
        out = rep.build(rows, now_ts=2_000_000_000.0)
        assert out["unscored"] == 1
        assert out["history"]["n"] == 5

    def test_forward_holds_only_trades_opened_after_the_rule_was_frozen(self):
        before = _row(0, -1.0, start=FROZEN_TS - 3_600.0)
        after = [_row(i, 1.0, start=FROZEN_TS + 60.0) for i in range(1, 4)]
        out = rep.build([before] + after, now_ts=FROZEN_TS + 10 * DAY)
        assert out["history"]["n"] == 4
        assert out["forward"]["n"] == 3
        assert out["forward"]["as_traded_r"] == pytest.approx(3.0)

    def test_a_forward_trade_is_still_judged_on_evidence_from_before_the_freeze(self):
        # The freeze splits the SCORE, not the evidence: a book proven by
        # earlier trades is at full size on its first forward trade.
        rows = [_row(i, 1.0 if i % 2 else 0.9, start=FROZEN_TS - 40 * 3_600.0)
                for i in range(25)]
        rows.append(_row(99, 0.0, start=FROZEN_TS + 60.0, step=0.0))
        out = rep.build(rows, now_ts=FROZEN_TS + DAY)
        assert out["forward"]["n"] == 1
        assert out["forward"]["mean_multiplier"] == pytest.approx(1.0)


# ── for_window: the switch, the trade table, the error ───────────────────────

class _Table:
    def __init__(self, result):
        self.result, self.calls = result, []

    async def closed_trades(self, engine, days, today=False):
        self.calls.append(days)
        return self.result


def _run(monkeypatch, *, enabled, table):
    monkeypatch.setattr(rep, "_settings", lambda: {"adaptive_risk_observe_enabled": enabled})
    monkeypatch.setattr(rep, "_trade_table", table)
    return asyncio.run(rep.for_window(object(), 365))


def test_off_it_says_so_and_reads_nothing(monkeypatch):
    table = _Table({"rows": [_row(1, 1.0)], "error": None})
    assert _run(monkeypatch, enabled=0, table=table) == {"enabled": False}
    assert table.calls == []


def test_a_settings_row_without_the_column_is_off(monkeypatch):
    table = _Table({"rows": [], "error": None})
    monkeypatch.setattr(rep, "_settings", lambda: {})
    monkeypatch.setattr(rep, "_trade_table", table)
    assert asyncio.run(rep.for_window(object(), 365)) == {"enabled": False}
    assert table.calls == []


def test_on_it_reads_the_table_once_and_reports(monkeypatch):
    table = _Table({"rows": [_row(i, 1.0 if i % 2 else 0.9) for i in range(25)], "error": None})
    out = _run(monkeypatch, enabled=1, table=table)
    assert table.calls == [365]
    assert out["enabled"] is True
    assert out["history"]["n"] == 25
    assert out["books"][0]["tier"] == "proven"


def test_a_trade_table_error_is_passed_on_not_scored_as_no_trades(monkeypatch):
    table = _Table({"rows": [], "error": "MT5 bridge is not connected"})
    out = _run(monkeypatch, enabled=1, table=table)
    assert out == {"enabled": True, "note": "MT5 bridge is not connected"}


# ── the report when the rule is sizing trades (phase 2) ──────────────────────

def _run_with(monkeypatch, settings, table):
    monkeypatch.setattr(rep, "_settings", lambda: settings)
    monkeypatch.setattr(rep, "_trade_table", table)
    return asyncio.run(rep.for_window(object(), 365))


def test_it_says_when_the_rule_is_sizing_trades(monkeypatch):
    table = _Table({"rows": [_row(1, 1.0)], "error": None})
    out = _run_with(monkeypatch, {"adaptive_risk_observe_enabled": 1,
                                  "adaptive_risk_act_enabled": 1}, table)
    assert out["acting"] is True


def test_watching_alone_is_not_reported_as_sizing(monkeypatch):
    # The control: a card that said "sizing your trades" while it was only
    # watching would be believed.
    table = _Table({"rows": [_row(1, 1.0)], "error": None})
    out = _run_with(monkeypatch, {"adaptive_risk_observe_enabled": 1,
                                  "adaptive_risk_act_enabled": 0}, table)
    assert "acting" not in out


def test_sizing_with_the_display_switch_off_still_shows_the_report(monkeypatch):
    # A rule that is cutting lots must never be invisible.
    table = _Table({"rows": [_row(1, 1.0)], "error": None})
    out = _run_with(monkeypatch, {"adaptive_risk_observe_enabled": 0,
                                  "adaptive_risk_act_enabled": 1}, table)
    assert out["enabled"] is True and out["acting"] is True
    assert table.calls == [365]


def test_a_trade_table_error_while_sizing_still_says_it_is_sizing(monkeypatch):
    table = _Table({"rows": [], "error": "MT5 bridge is not connected"})
    out = _run_with(monkeypatch, {"adaptive_risk_act_enabled": 1}, table)
    assert out == {"enabled": True, "acting": True, "note": "MT5 bridge is not connected"}


def test_the_sizing_step_and_the_report_read_the_same_trades():
    # One reader of the rows, so the card and the order cannot disagree about
    # which trades count.
    rows = [_row(3, 1.0), {"source": "x", "strategy": "y", "open_ts": 1, "close_ts": 2, "rr": None},
            _row(1, -1.0)]
    trades = rep.trades_from(rows)
    assert [t.r for t in trades] == [-1.0, 1.0]         # oldest first, the unscored row dropped
    assert rep.build(rows, 1e12)["history"]["n"] == len(trades)
