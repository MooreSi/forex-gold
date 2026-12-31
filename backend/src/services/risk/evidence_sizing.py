"""Adaptive risk, acting: cut a new trade's lot by its book's own record.

docs/todo/032 phase 2 (owner sign-off 2026-12-31, demo account). Phase 1 only
displays the rule in `evidence_risk`; this is the one place that sizes by it,
behind its own switch, `adaptive_risk_act_enabled`.

**Off (the default), `scale_lot` returns the lot it was given and reads
nothing.** On, an automated trade's lot is multiplied by the standing of its
book (source, strategy): x1.00 proven, x0.50 unproven, x0.25 failing, from
that book's newest 100 closed trades. The same rule, constants and reader of
the trade table as the card on Trading > Risk, so the two cannot disagree.

What it will not do:

  * **size up.** The result is never more than the lot it was given. It is
    applied last, after the channel scorecard and volatility sizing, so "never
    more" means never more than the app would otherwise have sent.
  * **go under the broker's minimum.** A cut that lands below 0.01 trades
    0.01: the book keeps producing evidence, which is why the rule keeps a
    quarter rather than standing a book down.
  * **cut a lot a person typed.** Callers do not call this for one.
  * **cut a template that stages its own lots in the EA** (override off, no
    template risk %). The EA would ignore the smaller lot it was sent and the
    trade row would record a cut that never happened.
  * **hold an order up or stop one.** The trade history is read at most once
    in `TTL_S`, with `FETCH_TIMEOUT_S` to answer. When it cannot be read the
    last good reading is used, and with none the lot is left as sized: the
    size every trade had before this existed. Never a refusal.

The three callers are pinned in `tests/risk/test_evidence_sizing.py`. Instant
market entry is not one of them.

**The evidence does not say this makes money.** On 1,709 closed trades the
rule lost less (-75.9R against -207.8R), but 113.5R of that was from trading
smaller and the choosing failed its pre-registered bar (docs/todo/032 s.6).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any, Mapping, Optional

from backend.src.db import database as _db
from backend.src.services.risk import evidence_risk as _rule
from backend.src.services.risk import lot_sizing as _lots

_log = logging.getLogger(__name__)

SETTING = "adaptive_risk_act_enabled"
# The card's own default window, so the order and the card judge one history.
DAYS = 365
# A standing only moves when a trade closes; five minutes stale is harmless.
TTL_S = 300.0
# The longest an order may wait on the history. Past it, see the docstring.
FETCH_TIMEOUT_S = 3.0

_cache: dict[str, Any] = {"at": 0.0, "standing": None}


def reset_cache() -> None:
    _cache.update(at=0.0, standing=None)


# Demo and live hold different trade tables (20-trading-safety.md, "Demo/live
# cache staleness").
_db.register_cache_invalidator(reset_cache)


def _on(rs: Mapping) -> bool:
    try:
        return bool(int(rs.get(SETTING) or 0))
    except (TypeError, ValueError, AttributeError):
        return False


def book_for(source: Optional[str], strategy: Optional[str]) -> _rule.Book:
    """The (source, strategy) a trade opened now will carry in the trade
    table, from the `tg_source` and `strategy` its row is written with."""
    from backend.src.services.analytics import labels as _labels
    raw = source or ""
    name = _labels.trade_channel_label(raw) or _labels.trade_source_label(raw)
    return (str(name).strip(), str(_labels.strategy_display_label(strategy or "")).strip())


def cut(lot: float, multiplier: float) -> float:
    """`lot` times `multiplier`, rounded DOWN to the 0.01 step, never above
    `lot` and never below the broker's minimum."""
    size = float(lot)
    mult = float(multiplier)
    if mult >= 1.0:
        return size
    stepped = math.floor(size * max(0.0, mult) * 100 + 1e-6) / 100
    return round(min(size, max(_lots.MIN_LOT, stepped)), 2)


async def _closed_rows(bridge: Any) -> list[dict]:
    """The trade table's rows, or an exception when it could not be read."""
    from backend.src.services.analytics import trade_table as _table
    table = await _table.closed_trades(bridge, DAYS)
    if table.get("error"):
        raise RuntimeError(table["error"])
    return table.get("rows") or []


async def _standing(bridge: Any) -> Optional[dict]:
    held = _cache["standing"]
    if held is not None and time.monotonic() - _cache["at"] < TTL_S:
        return held
    if bridge is None:
        return held
    try:
        rows = await asyncio.wait_for(_closed_rows(bridge), FETCH_TIMEOUT_S)
        from backend.src.services.analytics import evidence_risk_report as _report
        # The table's stamps are on the broker's clock, which runs ahead of
        # this machine's, so "now" is after all of them (as the report has it).
        standing = _rule.standing(_report.trades_from(rows), math.inf)
    except Exception as exc:
        _log.warning("[AdaptiveRisk] trade history unreadable (%s): %s",
                     str(exc) or type(exc).__name__,
                     "keeping the last reading" if held is not None else "lot left as sized")
        return held
    _cache.update(at=time.monotonic(), standing=standing)
    return standing


async def scale_lot(lot: float, rs: Mapping, *, bridge: Any, source: Optional[str],
                    strategy: Optional[str], template: Optional[Mapping] = None) -> float:
    """`lot`, cut by its book's standing when the switch is on; else `lot`."""
    if not _on(rs):
        return lot
    try:
        size = float(lot or 0.0)
        if size < _lots.MIN_LOT:
            return lot      # refusing it is the caller's job, not a floor's
        if template is not None and _lots.template_sizes_its_own_legs(rs, template):
            _log.info("[AdaptiveRisk] %s: not cut, the template stages its own lots", source)
            return lot
        standing = await _standing(bridge)
        if standing is None:
            return lot
        book = book_for(source, strategy)
        verdict = standing.get(book) or _rule.judge([])
        sized = cut(size, verdict.multiplier)
        if sized != size:
            _log.info("[AdaptiveRisk] %s | %s: lot %.2f -> %.2f (x%.2f, %s on %d closed trades)",
                      book[0], book[1], size, sized, verdict.multiplier, verdict.tier, verdict.n)
        return sized
    except Exception as exc:
        _log.warning("[AdaptiveRisk] sizing step failed (%s): lot left as sized", exc)
        return lot
