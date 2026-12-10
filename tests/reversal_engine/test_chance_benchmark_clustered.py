"""The chance benchmark's z, allowing for signals that overlap in time.

`score`'s z treats every signal as an independent coin. They are not: the
engine raises several signals on the same move within the same hour, and they
win or lose together, so the textbook variance is too small and |z| too large
(2026-12-10 review). `z_clustered` sums the excess wins per UTC hour first and
takes the variance across hours, the standard cluster-robust estimate.

Read-only maths; nothing here touches a broker or a trading decision.
"""
from __future__ import annotations

import pytest

from backend.src.services.reversal_engine import chance_benchmark as cb

HOUR = 3600.0


def _row(win: bool, hour: int) -> dict:
    # sl 3, tp1 1 from the fill: chance 0.75
    return {"outcome": "win" if win else "loss", "sl_dist": 3.0,
            "trigger_price": 100.0, "tp1": 101.0, "trigger_time": hour * HOUR,
            "net_pnl_dollars": 1.0 if win else -3.0}


def _rows(n_hours: int, win_rate: float, copies: int = 1) -> list[dict]:
    rows = []
    for h in range(n_hours):
        win = (h % 100) < win_rate * 100
        rows.extend(_row(win, h) for _ in range(copies))
    return rows


def test_independent_signals_read_the_same_both_ways():
    """One signal per hour at exactly the chance rate: the cluster variance
    equals the binomial one, so the two z agree (negative control)."""
    g = cb.score(_rows(400, 0.75))
    assert g["z"] == pytest.approx(0.0)
    assert g["z_clustered"] == pytest.approx(0.0)


def test_one_signal_per_hour_clustered_z_matches_the_textbook_z():
    g = cb.score(_rows(400, 0.60))
    assert g["z_clustered"] == pytest.approx(g["z"], rel=0.35)


def test_copies_in_the_same_hour_inflate_z_but_not_the_clustered_z():
    once = cb.score(_rows(400, 0.60))
    four = cb.score(_rows(400, 0.60, copies=4))
    assert four["z"] == pytest.approx(2 * once["z"], rel=0.01)
    assert four["z_clustered"] == pytest.approx(once["z_clustered"], rel=0.01)


def test_too_few_hours_is_no_answer_not_a_number():
    g = cb.score(_rows(10, 0.60, copies=20))
    assert g["z"] is not None
    assert g["z_clustered"] is None


def test_an_empty_group_has_no_clustered_z():
    assert cb.score([])["z_clustered"] is None
