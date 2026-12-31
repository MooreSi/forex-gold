"""Adaptive risk, observe only: what the rule would do, and what it would have
been worth (docs/todo/032).

Reads the Analysis table's own closed trades, so this and the table cannot
disagree on which trades there were, and answers two questions:

  * `books`: the size multiplier the NEXT trade in each (source, strategy)
    would open under, from `risk/evidence_risk`.
  * a scoreboard in R, each trade one unit of the risk it was taken at:

        A = sum R                       as traded
        B = sum multiplier x R          under the rule
        C = mean multiplier x A         the same total exposure, spread flat

    `size_only_r` = C - A is what trading smaller was worth. Any rule that
    cuts size "beats" a losing book that way, so it is shown and never counted.
    `skill_r` = B - C is what choosing WHERE to cut was worth, with a 95%
    interval from resampling whole days (trades minutes apart ride one move)
    and both chronological halves. "pass" needs the interval above zero AND
    both halves positive; under `MIN_SCORED` trades there is no verdict.

`history` scores every trade in the window. `forward` scores only trades
opened after the rule was frozen (`evidence_risk.FROZEN_ON`), which it has
never seen; the evidence behind each of those trades still includes the
history before the freeze, as it would live.

Read-only, and off unless `adaptive_risk_observe_enabled` is on. Changes no lot
size, order, stop or target: nothing that sizes or places an order reads this.
"""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

import numpy as np

from backend.src.services.analytics import trade_table as _trade_table
from backend.src.services.risk import evidence_risk as _rule

__all__ = ["for_window", "build", "scoreboard", "trades_from"]

SETTING = "adaptive_risk_observe_enabled"
# Phase 2: the switch that makes `risk/evidence_sizing` cut lots by this rule.
# Read here only to say so on the card, and to keep the card up while it acts.
ACT_SETTING = "adaptive_risk_act_enabled"
MIN_SCORED = 200
RESAMPLES = 4_000
_SEED = 32

# The first stamp the rule has never seen: midnight after the freeze day, read
# the way the trade table stamps a trade.
_FORWARD_FROM = (datetime.strptime(_rule.FROZEN_ON, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                 + timedelta(days=1)).timestamp()

Scored = tuple[str, float, float]      # (day, multiplier, R)


def _settings() -> dict:
    from backend.src.services.risk import risk_settings_repo
    return risk_settings_repo.get_risk_settings() or {}


def _profit_factor(values: Sequence[float]) -> Optional[float]:
    gains = sum(v for v in values if v > 0)
    losses = -sum(v for v in values if v < 0)
    return gains / losses if losses > 0 else None


def _skill(part: Sequence[Scored]) -> float:
    if not part:
        return 0.0
    a = sum(r for _, _, r in part)
    b = sum(m * r for _, m, r in part)
    return b - (sum(m for _, m, _ in part) / len(part)) * a


def _skill_interval(scored: Sequence[Scored]) -> list[float]:
    """95% interval for the skill, resampling whole days with replacement."""
    days: dict[str, list[float]] = {}
    for day, m, r in scored:
        agg = days.setdefault(day, [0.0, 0.0, 0.0, 0.0])
        agg[0] += r
        agg[1] += m * r
        agg[2] += m
        agg[3] += 1.0
    if not days:
        return [0.0, 0.0]
    table = np.asarray(list(days.values()))
    pick = np.random.default_rng(_SEED).integers(0, len(table), size=(RESAMPLES, len(table)))
    a, b, m, n = (table[pick, col].sum(axis=1) for col in range(4))
    skill = b - (m / n) * a
    return [float(np.percentile(skill, 2.5)), float(np.percentile(skill, 97.5))]


def scoreboard(scored: Sequence[Scored]) -> dict:
    """The rule's score over `scored`, which must be in time order."""
    n = len(scored)
    a = sum(r for _, _, r in scored)
    b = sum(m * r for _, m, r in scored)
    mean_mult = sum(m for _, m, _ in scored) / n if n else 0.0
    c = mean_mult * a
    half = n // 2
    halves = [_skill(scored[:half]), _skill(scored[half:])]
    interval = _skill_interval(scored)
    if n < MIN_SCORED:
        verdict = "insufficient"
    elif interval[0] > 0 and halves[0] > 0 and halves[1] > 0:
        verdict = "pass"
    else:
        verdict = "fail"
    return {
        "n": n,
        "as_traded_r": a,
        "allocator_r": b,
        "flat_r": c,
        "mean_multiplier": mean_mult,
        "size_only_r": c - a,
        "skill_r": b - c,
        "skill_ci": interval,
        "halves": halves,
        "pf_as_traded": _profit_factor([r for _, _, r in scored]),
        "pf_allocator": _profit_factor([m * r for _, m, r in scored]),
        "min_scored": MIN_SCORED,
        "verdict": verdict,
    }


def _trade(row: dict) -> Optional[_rule.Trade]:
    try:
        if row.get("rr") is None:
            return None
        return _rule.Trade(
            book=(str(row.get("source") or "").strip(), str(row.get("strategy") or "").strip()),
            open_ts=float(row["open_ts"]), close_ts=float(row["close_ts"]), r=float(row["rr"]))
    except (KeyError, TypeError, ValueError):
        return None


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def trades_from(rows: Sequence[dict]) -> list[_rule.Trade]:
    """The trade table's rows as the rule reads them, oldest first. The one
    reader, shared with `risk/evidence_sizing`, so the card and the order
    cannot disagree about which trades count."""
    return sorted((t for t in map(_trade, rows) if t is not None), key=lambda t: t.open_ts)


def build(rows: Sequence[dict], now_ts: float) -> dict:
    """The whole report from the trade table's rows."""
    trades = trades_from(rows)
    verdicts = _rule.replay(trades)
    scored = [(_day(t.open_ts), v.multiplier, t.r) for t, v in zip(trades, verdicts)]
    forward = [s for t, s in zip(trades, scored) if t.open_ts >= _FORWARD_FROM]

    count: dict[_rule.Book, int] = {}
    last: dict[_rule.Book, float] = {}
    for t in trades:
        count[t.book] = count.get(t.book, 0) + 1
        last[t.book] = max(last.get(t.book, 0.0), t.close_ts)
    books = [{
        "source": book[0], "strategy": book[1], "trades": count[book],
        "window_trades": ev.n, "mean_r": ev.mean_r, "t": ev.t,
        "tier": ev.tier, "multiplier": ev.multiplier, "last_close_ts": last[book],
    } for book, ev in _rule.standing(trades, now_ts).items()]
    books.sort(key=lambda b: b["last_close_ts"], reverse=True)

    return {
        "enabled": True,
        "frozen_on": _rule.FROZEN_ON,
        "policy": {"window": _rule.WINDOW, "min_trades": _rule.MIN_TRADES,
                   "t_bar": _rule.T_BAR, "proven": _rule.PROVEN,
                   "unproven": _rule.UNPROVEN, "failing": _rule.FAILING},
        "books": books,
        "history": scoreboard(scored),
        "forward": scoreboard(forward),
        "unscored": len(rows) - len(trades),
    }


async def for_window(engine: Any, days: int) -> dict:
    """The report for the last `days`, or `{"enabled": False}` with the switch
    off, in which case nothing is read. While the rule is sizing trades the
    report is on whatever the display switch says, and carries `acting`."""
    settings = _settings()
    acting = bool(settings.get(ACT_SETTING, 0))
    if not (acting or bool(settings.get(SETTING, 0))):
        return {"enabled": False}
    said = {"acting": True} if acting else {}
    table = await _trade_table.closed_trades(engine, days)
    if table.get("error"):
        return {"enabled": True, **said, "note": table["error"]}
    # Every row in the table is a closed trade, and its stamps are on the
    # broker's clock, which runs ahead of this machine's. So "now" for the
    # standing verdicts is after all of them, not time.time().
    return {**await asyncio.to_thread(build, table.get("rows") or [], math.inf), **said}
