"""Adaptive risk, the rule itself (docs/todo/032).

A book is (source, strategy). When a trade opens, the book's trades that had
CLOSED before it (newest 100) decide a multiplier: 1.00 proven, 0.50 unproven,
0.25 failing. Never above 1.0.

Pure: numbers in, a verdict out. Nothing here reads a database, a setting or a
broker, and no order-path package imports this module (pinned at the bottom).
Since 2026-12-31 an order can be sized by it, but only through
`risk/evidence_sizing`, behind its own switch: see test_evidence_sizing.py.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from backend.src.services.risk import evidence_risk as er

REPO = pathlib.Path(__file__).resolve().parents[2]


def _t(book, open_ts, close_ts, r):
    return er.Trade(book=book, open_ts=float(open_ts), close_ts=float(close_ts), r=float(r))


# ── the constants are the pre-registered ones ────────────────────────────────

def test_the_rule_is_the_one_written_down_before_the_retrospective():
    assert (er.WINDOW, er.MIN_TRADES, er.T_BAR) == (100, 20, 1.0)
    assert (er.PROVEN, er.UNPROVEN, er.FAILING) == (1.0, 0.5, 0.25)
    assert er.FROZEN_ON == "2026-12-30"


# ── judge: one book's closed R, oldest first ─────────────────────────────────

class TestJudge:
    def test_too_few_trades_is_unproven_however_good_they_look(self):
        ev = er.judge([1.0, 0.9] * 9 + [1.0])
        assert ev.n == 19
        assert (ev.tier, ev.multiplier) == ("unproven", 0.5)

    def test_twenty_clear_winners_are_proven(self):
        # The control for the test above: one more trade crosses MIN_TRADES.
        ev = er.judge([1.0, 0.9] * 10)
        assert ev.n == 20
        assert (ev.tier, ev.multiplier) == ("proven", 1.0)
        assert ev.mean_r == pytest.approx(0.95)
        assert ev.t >= 1.0

    def test_clear_losers_are_failing(self):
        ev = er.judge([-1.0, -0.9] * 15)
        assert (ev.tier, ev.multiplier) == ("failing", 0.25)
        assert ev.t <= -1.0

    def test_a_positive_mean_inside_the_noise_is_unproven(self):
        # mean +0.02, sd 1.0, n 30 -> t about 0.11
        ev = er.judge([1.02, -0.98] * 15)
        assert ev.mean_r == pytest.approx(0.02)
        assert abs(ev.t) < 1.0
        assert (ev.tier, ev.multiplier) == ("unproven", 0.5)

    def test_a_negative_mean_inside_the_noise_is_unproven_not_failing(self):
        ev = er.judge([0.98, -1.02] * 15)
        assert ev.mean_r == pytest.approx(-0.02)
        assert (ev.tier, ev.multiplier) == ("unproven", 0.5)

    def test_identical_results_have_no_spread_to_judge_by(self):
        # sd 0 would divide by zero. The rule as written down on 2026-12-30
        # calls that unproven, in both directions, and it stays as written.
        for same in (0.5, -1.0, 0.0):
            ev = er.judge([same] * 25)
            assert (ev.tier, ev.t) == ("unproven", None)

    def test_only_the_newest_hundred_count(self):
        ev = er.judge([-1.0, -0.9] * 50 + [1.0, 0.9] * 50)
        assert ev.n == 100
        assert ev.tier == "proven"

    def test_inside_the_window_old_losers_still_count(self):
        # Control for the window: 60 old losers and 40 new winners are all
        # inside it, and the losers outweigh.
        ev = er.judge([-1.0, -0.9] * 30 + [1.0, 0.9] * 20)
        assert ev.n == 100
        assert ev.mean_r < 0

    def test_no_evidence_at_all_is_unproven(self):
        ev = er.judge([])
        assert (ev.n, ev.mean_r, ev.t) == (0, None, None)
        assert (ev.tier, ev.multiplier) == ("unproven", 0.5)

    @pytest.mark.parametrize("history", [
        [], [5.0] * 200, [-5.0] * 200, [1.0, -1.0] * 60, [3.0, 2.5] * 10,
    ])
    def test_the_multiplier_is_never_above_one(self, history):
        assert 0.25 <= er.judge(history).multiplier <= 1.0


# ── replay: what each trade would have been sized at when it opened ──────────

class TestReplay:
    def _winners(self, book, n, start=0.0):
        return [_t(book, start + i * 10, start + i * 10 + 5, 1.0 if i % 2 else 0.9)
                for i in range(n)]

    def test_each_trade_sees_only_what_had_closed_before_it_opened(self):
        book = ("Reversal Engine", "Template: A")
        trades = self._winners(book, 21)
        out = er.replay(trades)
        assert [e.n for e in out] == list(range(21))
        assert out[19].tier == "unproven"      # 19 closed before it
        assert out[20].tier == "proven"        # 20 closed before it

    def test_a_trade_still_open_is_not_evidence(self):
        book = ("Reversal Engine", "Template: A")
        trades = self._winners(book, 19)
        # The twentieth winner opens at 190 and closes at 300.
        trades.append(_t(book, 190, 300, 1.0))
        late = _t(book, 250, 260, 0.0)         # opens while it is still open
        assert er.replay(trades + [late])[-1].n == 19
        assert er.replay(trades + [late])[-1].tier == "unproven"

    def test_the_same_trade_closed_in_time_is_evidence(self):
        # Control: move that close to before the late trade's open.
        book = ("Reversal Engine", "Template: A")
        trades = self._winners(book, 19)
        trades.append(_t(book, 190, 249, 1.0))
        late = _t(book, 250, 260, 0.0)
        assert er.replay(trades + [late])[-1].n == 20
        assert er.replay(trades + [late])[-1].tier == "proven"

    def test_a_close_in_the_same_second_as_the_open_is_not_evidence(self):
        # Stamps are whole seconds, so which came first is unknown. Not
        # counting it is the direction that cannot look ahead, and it is also
        # what keeps a zero-length trade from being evidence for itself.
        book = ("Reversal Engine", "Template: A")
        trades = self._winners(book, 19)
        trades.append(_t(book, 190, 250, 1.0))
        late = _t(book, 250, 260, 0.0)
        assert er.replay(trades + [late])[-1].n == 19
        instant = _t(book, 400, 400, 1.0)
        assert er.replay(trades + [instant])[-1].n == 20     # the 20 before it, not itself

    def test_books_do_not_share_evidence(self):
        good = ("Reversal Engine", "Template: A")
        bad = ("Gold Channel", "Template: A")
        trades = self._winners(good, 25)
        trades += [_t(bad, 1000 + i * 10, 1000 + i * 10 + 5, -1.0 if i % 2 else -0.9)
                   for i in range(25)]
        trades += [_t(good, 5000, 5005, 0.0), _t(bad, 5000, 5005, 0.0)]
        out = er.replay(trades)
        assert out[-2].tier == "proven"
        assert out[-1].tier == "failing"

    def test_the_answer_comes_back_in_the_order_the_trades_were_given(self):
        book = ("Reversal Engine", "Template: A")
        trades = self._winners(book, 22)
        forward = er.replay(trades)
        backward = er.replay(list(reversed(trades)))
        assert [e.n for e in backward] == [e.n for e in reversed(forward)]


# ── standing: what the next trade in each book would get now ─────────────────

class TestStanding:
    def test_it_reads_every_trade_closed_by_now(self):
        book = ("Reversal Engine", "Template: A")
        trades = [_t(book, i * 10, i * 10 + 5, 1.0 if i % 2 else 0.9) for i in range(20)]
        assert er.standing(trades, now_ts=1000)[book].tier == "proven"

    def test_a_trade_that_closes_later_than_now_is_left_out(self):
        book = ("Reversal Engine", "Template: A")
        trades = [_t(book, i * 10, i * 10 + 5, 1.0 if i % 2 else 0.9) for i in range(20)]
        assert er.standing(trades, now_ts=190)[book].n == 19


# ── no order-path package reads this directly (evidence_sizing is the door) ──

ORDER_PATH_PACKAGES = ("trading", "positions", "broker", "signals", "reversal_engine",
                       "breakout_signal", "trend_pa", "setforget", "dpm")


def _importers(root: pathlib.Path, needle: str) -> list[str]:
    hits = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [f"{node.module or ''}.{a.name}" for a in node.names] + [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any(needle in n for n in names):
                hits.append(str(path))
    return hits


def test_no_order_path_package_imports_the_allocator():
    services = REPO / "backend" / "src" / "services"
    found = []
    for pkg in ORDER_PATH_PACKAGES:
        found += _importers(services / pkg, "evidence_risk")
    assert found == []
    # The sizing modules beside it in risk/ must not read it either.
    for name in ("lot_sizing.py", "sizing_policy.py", "governor.py", "vol_target.py"):
        tree_hits = [h for h in _importers(services / "risk", "evidence_risk")
                     if h.endswith(name)]
        assert tree_hits == []


def test_that_scanner_can_find_an_import(tmp_path):
    (tmp_path / "planted.py").write_text(
        "from backend.src.services.risk import evidence_risk\n", encoding="utf-8")
    (tmp_path / "clean.py").write_text("import math\n", encoding="utf-8")
    assert _importers(tmp_path, "evidence_risk") == [str(tmp_path / "planted.py")]
