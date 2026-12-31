"""Adaptive risk: how much size a book has earned (docs/todo/032).

A book is (source, strategy). When a trade opens, the book's trades that had
CLOSED before it, newest `WINDOW`, decide a multiplier on the size the Risk
page would otherwise give it:

    fewer than MIN_TRADES, or anything not below ...... UNPROVEN  x0.50
    mean R > 0 and t >= +T_BAR ........................ PROVEN    x1.00
    mean R < 0 and t <= -T_BAR ........................ FAILING   x0.25

with t = mean / (sd / sqrt(n)). Never above 1.0: this can only take risk off.
The floor is not zero, because a book that stops trading stops producing the
evidence that could bring it back.

**The numbers are constants, not settings.** They were written down on
`FROZEN_ON` before the retrospective in the spec was run, and every trade
opened after that day is one the rule has never seen. A rule that can be
retuned after reading its own score cannot be forward-tested, so moving any of
them means a new freeze date and a forward test that starts again.

**Two readers, and only two.** The report (`analytics/evidence_risk_report`)
shows it; `risk/evidence_sizing` cuts a lot by it, behind its own switch, off
by default (phase 2, owner sign-off 2026-12-31). No order-path package imports
this module itself: `tests/risk/test_evidence_risk.py` fails if one does, and
`tests/risk/test_evidence_sizing.py` pins the three callers of the sizing step.

Pure: trades in, verdicts out.
"""
from __future__ import annotations

import math
import statistics
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Sequence

WINDOW = 100
MIN_TRADES = 20
T_BAR = 1.0
PROVEN, UNPROVEN, FAILING = 1.0, 0.5, 0.25
FROZEN_ON = "2026-12-30"

Book = tuple[str, str]


@dataclass(frozen=True)
class Trade:
    book: Book
    open_ts: float
    close_ts: float
    r: float


@dataclass(frozen=True)
class Evidence:
    n: int
    mean_r: Optional[float]
    t: Optional[float]
    tier: str
    multiplier: float


def _unproven(n: int, mean_r: Optional[float] = None) -> Evidence:
    return Evidence(n, mean_r, None, "unproven", UNPROVEN)


def judge(closed_r: Sequence[float]) -> Evidence:
    """The verdict on one book from its closed R, oldest first."""
    recent = list(closed_r)[-WINDOW:]
    n = len(recent)
    if n == 0:
        return _unproven(0)
    mean_r = statistics.fmean(recent)
    if n < MIN_TRADES:
        return _unproven(n, mean_r)
    sd = statistics.pstdev(recent)
    if sd <= 0:
        return _unproven(n, mean_r)
    t = mean_r / (sd / math.sqrt(n))
    if mean_r > 0 and t >= T_BAR:
        return Evidence(n, mean_r, t, "proven", PROVEN)
    if mean_r < 0 and t <= -T_BAR:
        return Evidence(n, mean_r, t, "failing", FAILING)
    return Evidence(n, mean_r, t, "unproven", UNPROVEN)


def _by_close(trades: Sequence[Trade]) -> dict[Book, tuple[list[float], list[float]]]:
    """Per book: close times ascending, and the R beside each."""
    grouped: dict[Book, list[Trade]] = defaultdict(list)
    for trade in trades:
        grouped[trade.book].append(trade)
    out = {}
    for book, rows in grouped.items():
        rows.sort(key=lambda x: x.close_ts)
        out[book] = ([x.close_ts for x in rows], [x.r for x in rows])
    return out


def replay(trades: Sequence[Trade]) -> list[Evidence]:
    """The verdict each trade would have opened under, in the order given.

    A trade counts as evidence for another only if it had closed BEFORE that
    one opened. One still open then is not known yet, and one that closed in
    the same second is not counted either: stamps are whole seconds, so which
    came first is unknown.
    """
    closed = _by_close(trades)
    out = []
    for trade in trades:
        closes, rs = closed[trade.book]
        known = bisect_left(closes, trade.open_ts)
        out.append(judge(rs[:known]))
    return out


def standing(trades: Sequence[Trade], now_ts: float) -> dict[Book, Evidence]:
    """The verdict the next trade in each book would open under at `now_ts`."""
    out = {}
    for book, (closes, rs) in _by_close(trades).items():
        out[book] = judge(rs[:bisect_right(closes, now_ts)])
    return out
