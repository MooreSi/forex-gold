"""Does the Reversal Engine beat chance? docs/todo/reversal-engine/220.

A driftless random walk started between a stop `SL` points away and a target
`TP` points away reaches the target first with probability `SL / (SL + TP)`.
That is the gambler's-ruin result, and it is the no-edge assumption
Black-Scholes is built on. So it is the win rate an entry with NO
directional skill would score with the same geometry, and the only honest
thing to compare the engine's win rate to.

Measured 2026-09-22 over 1,902 virtual signals since 1 Sep: chance 75.4%,
engine 75.2%. A 75% win rate that is all geometry, and a loss after costs.

**Read-only. Nothing here feeds a trading decision.** The panel is the only
reader.

Each row is scored on the geometry its outcome came from. A row on the
engine's 50/30/20 ladder wins when its first target comes before its stop, so
its chance is `sl_dist` against `tp1`. Since 2026-11-07 (4a5094d6) a row
stamped `template:<name>` is walked on that EA template instead, and wins when
the whole trade nets a profit. Its chance is the template's own stop against
the smallest move after which a fall back to that stop still nets a profit
(`_lock_in_geometry`). Scored against the engine's geometry instead, the VPS's
virtual win rate fell from 74.8% on 6 Nov to 46.8% on 9 Nov with R per trade
unchanged, and the 14-day verdict read z = -15.9 (fixed 2026-11-27).

Costs are not in the chance rate, which is why `mean_net` sits beside it --
beating chance on wins is necessary, not sufficient.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from functools import lru_cache
from typing import Iterable, Optional, Sequence

# Verdict bar. Three, not two: ~40 groups are scored on every load, and at
# z >= 2 one of them clears by luck nearly every time.
Z_BAR = 3.0
MIN_N = 100
RECENT_DAYS = 14
# `z_clustered` needs this many distinct UTC hours: a cluster-robust variance
# over a handful of clusters is noise, and None says so.
MIN_CLUSTERS = 30


# How finely `_lock_in_geometry` walks a template towards its last target.
# Template distances are whole pips (0.1 points); each level is also tried
# exactly, so a level between grid points is not rounded.
_PROBE_STEP_PTS = 0.1
# Where `benchmark` keeps a row's template walk once read, so ~10 group scores
# per row do not each parse its JSON again.
_WALKED = "_walked_geometry"


def chance_of_target(row: dict) -> Optional[float]:
    """P(target before stop) under no edge, or None when the row lacks either
    distance. None, never 1.0: a target at the entry is not a certain win the
    engine failed to beat, it is a row that cannot be scored.

    A row walked on its EA template is scored on that template's geometry,
    and is unscorable if the saved walk cannot be read: falling back to
    `tp1`/`sl_dist` there is the fault this replaced."""
    kind, walked = row[_WALKED] if _WALKED in row else _walked_geometry(
        row.get("virtual_exit_json"))
    if kind == "walked":
        if walked is None:
            return None
        risk, target = walked
        return risk / (risk + target)
    try:
        sl = float(row.get("sl_dist") or 0.0)
        tp1 = row.get("tp1")
        entry = row.get("trigger_price") or row.get("price_at_signal")
        if sl <= 0 or tp1 is None or entry is None:
            return None
        tp = abs(float(tp1) - float(entry))
        if tp <= 0:
            return None
        return sl / (sl + tp)
    except (TypeError, ValueError):
        return None


def _verdict(n: int, z: Optional[float]) -> str:
    if n < MIN_N:
        return "too few"
    if z is not None and z >= Z_BAR:
        return "beats chance"
    if z is not None and z <= -Z_BAR:
        return "worse than chance"
    return "no evidence"


def score(rows: Sequence[dict]) -> dict:
    """One group's comparison. `rows` must already be scorable win/loss rows."""
    ps = [chance_of_target(r) for r in rows]
    pairs = [(p, r) for p, r in zip(ps, rows) if p is not None]
    n = len(pairs)
    if n == 0:
        return {"n": 0, "expected_win_pct": None, "actual_win_pct": None,
                "excess_pct": None, "z": None, "z_clustered": None,
                "mean_net": None, "verdict": "too few"}
    wins = sum(1 for _, r in pairs if r.get("outcome") == "win")
    expected = sum(p for p, _ in pairs)
    var = sum(p * (1 - p) for p, _ in pairs)
    z = (wins - expected) / math.sqrt(var) if var > 0 else None
    nets = [float(r["net_pnl_dollars"]) for _, r in pairs
            if r.get("net_pnl_dollars") is not None]
    return {
        "n": n,
        "expected_win_pct": round(100.0 * expected / n, 2),
        "actual_win_pct": round(100.0 * wins / n, 2),
        "excess_pct": round(100.0 * (wins - expected) / n, 2),
        "z": None if z is None else round(z, 2),
        "z_clustered": _z_clustered(pairs),
        "mean_net": round(sum(nets) / len(nets), 2) if nets else None,
        "verdict": _verdict(n, z),
    }


def _z_clustered(pairs: list) -> Optional[float]:
    """z with the excess wins summed per UTC hour before taking the variance.

    Signals raised on the same move win or lose together, so treating each as
    an independent coin understates the variance and overstates |z| (2026-12-10
    review: four copies of one signal double the plain z). Summing each hour's
    wins-minus-expected first and squaring per hour is the cluster-robust
    estimate; with one signal per hour it equals the plain one on average.
    The verdict stays on the plain z; this is reported beside it."""
    by_hour: dict[int, float] = {}
    for p, r in pairs:
        hour = int(_when(r) // 3600)
        by_hour[hour] = by_hour.get(hour, 0.0) + ((1.0 if r.get("outcome") == "win" else 0.0) - p)
    if len(by_hour) < MIN_CLUSTERS:
        return None
    var = sum(e * e for e in by_hour.values())
    if var <= 0:
        return None
    return round(sum(by_hour.values()) / math.sqrt(var), 2)


def _bias_alignment(row: dict) -> str:
    bias = str(row.get("htf_bias_at_fill") or row.get("htf_bias") or "").lower()
    direction = str(row.get("direction") or "").upper()
    if bias not in ("bullish", "bearish") or direction not in ("BUY", "SELL"):
        return "neutral"
    return "with" if (bias == "bullish") == (direction == "BUY") else "against"


def _when(row: dict) -> float:
    return float(row.get("trigger_time") or row.get("created_at") or 0.0)


_GROUPINGS = {
    "level_type": lambda r: str(r.get("level_type") or "unknown"),
    "session": lambda r: str(r.get("session") or "unknown"),
    "bias": _bias_alignment,
    "hour": lambda r: str(datetime.fromtimestamp(_when(r), timezone.utc).hour),
}


def _executed(row: dict) -> bool:
    return row.get("live_exec_status") == "executed"


def _auc(scored: list[tuple[float, int]]) -> Optional[float]:
    from backend.src.services.reversal_engine.meta_label import auc
    return auc([x for x, _ in scored], [y for _, y in scored])


def _ml_auc(rows: Iterable[dict]) -> dict:
    """How well the ML gate's creation-time score ranked "made money".

    Out of sample by construction: `ml_prob` was written when the signal was
    created, before its outcome existed.
    """
    scored = [(float(r["ml_prob"]), 1 if float(r["net_pnl_dollars"]) > 0 else 0)
              for r in rows
              if r.get("ml_prob") is not None and r.get("net_pnl_dollars") is not None]
    auc = _auc(scored)
    return {"n": len(scored), "auc": None if auc is None else round(auc, 3)}


def _window(rows: list[dict], days: Optional[int]) -> dict:
    """The verdicts are over VIRTUAL rows only. An executed trade is closed by
    the EA template, whose target and stop are not this row's `tp1` and
    `sl_dist`, so its chance rate here is the wrong one: on 2026-09-23 that
    read 874 executed trades as z = -11 and dragged the overall verdict with
    them. They are reported apart, flagged `geometry: "engine"`, and kept out
    of every group. (A VIRTUAL row walked on its template is scored on that
    template's geometry instead, see `chance_of_target`; executed rows keep no
    walk to read.) The ML record is over all rows -- whether a score ranked
    "made money" does not depend on the exit geometry."""
    virtual = [r for r in rows if not _executed(r)]
    groups = {}
    for key, fn in _GROUPINGS.items():
        buckets: dict[str, list[dict]] = {}
        for r in virtual:
            buckets.setdefault(fn(r), []).append(r)
        groups[key] = sorted(({"name": name, **score(rs)} for name, rs in buckets.items()),
                             key=lambda g: -g["n"])
    executed = {**score([r for r in rows if _executed(r)]), "geometry": "engine"}
    return {"days": days, "overall": score(virtual), "groups": groups,
            "executed": executed, "ml_auc": _ml_auc(rows)}


def _walked_geometry(raw) -> tuple[str, Optional[tuple[float, float]]]:
    """Which geometry a row's outcome came from, read off `virtual_exit_json`.

    ("engine", None): no template walk, or one the walk refused, so the row
    ran the ladder over its own `sl_dist`/`tp1`. ("walked", (stop, target)):
    walked on its template. ("walked", None): a walk was saved but cannot be
    read, so the geometry behind the outcome is unknown.
    """
    if not raw:
        return ("engine", None)
    try:
        plan = json.loads(raw)
    except (TypeError, ValueError):
        return ("walked", None)
    if not isinstance(plan, dict):
        return ("walked", None)
    if plan.get("model") != "template":
        return ("engine", None)
    definition, state = plan.get("definition"), plan.get("state")
    if not isinstance(definition, dict) or not isinstance(state, dict):
        return ("walked", None)
    try:
        lot = float(state.get("lot") or 0.0)
    except (TypeError, ValueError):
        return ("walked", None)
    if lot <= 0:
        return ("walked", None)
    return ("walked", _lock_in_geometry(json.dumps(definition, sort_keys=True), lot))


@lru_cache(maxsize=64)
def _lock_in_geometry(definition: str, lot: float) -> Optional[tuple[float, float]]:
    """(stop, target) in points for a trade managed by this template.

    The target is the smallest favourable move after which a fall back to the
    stop still nets a profit. Before it, the trade loses at the stop; from it
    on, partials banked and a stop moved to breakeven or better mean it cannot.
    So under no edge it wins with p = stop / (stop + target). Found by walking
    the template itself through `TickWalk`, the rules the virtual trade ran
    on: up to each candidate move in turn, then straight back through the
    stop. Costs are left out, as for every other row. None when no move up to
    the last target locks in a profit, or the template has no stop.

    Cached by definition: a handful of templates cover thousands of rows.
    """
    from backend.src.services.backtest.template_simulator import pips_to_price
    from backend.src.services.backtest.template_tick_walk import TickWalk

    try:
        template = json.loads(definition)
        entry = 1000.0
        risk = TickWalk(template, entry, True, lot).risk
        levels = [pips_to_price(float(template.get(f"tp{n}_pips") or 0.0))
                  for n in range(1, 9)]
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    levels = [d for d in levels if d > 0]
    if risk <= 0 or not levels:
        return None
    steps = int(round(max(levels) / _PROBE_STEP_PTS))
    moves = sorted({round(k * _PROBE_STEP_PTS, 6) for k in range(1, steps + 1)}
                   | {round(d, 6) for d in levels})
    for i, move in enumerate(moves):
        walk = TickWalk(template, entry, True, lot)
        net = 0.0
        for d in moves[:i + 1]:
            # A hair past the level: a tick AT it can float to just short.
            mark = entry + d + 1e-9
            for ev in walk.step(mark, mark):
                net += (ev.price - entry) * ev.lots
            if walk.done:
                break
        if not walk.done:
            fall = entry - risk - 1.0
            for ev in walk.step(fall, fall):
                net += (ev.price - entry) * ev.lots
        if net > 1e-9:
            return (risk, move)
    return None


def _read_walk(row: dict) -> dict:
    """The row with its saved template walk read once, its JSON dropped."""
    if "virtual_exit_json" not in row:
        return row
    out = dict(row)
    out[_WALKED] = _walked_geometry(out.pop("virtual_exit_json"))
    return out


def benchmark(rows: Iterable[dict], now: float) -> dict:
    """The full report: every closed win/loss row, then the last 14 days."""
    usable = [r for r in (_read_walk(r) for r in rows or ())
              if r.get("outcome") in ("win", "loss") and chance_of_target(r) is not None]
    cutoff = now - RECENT_DAYS * 86400
    recent = [r for r in usable if _when(r) >= cutoff]
    return {"all": _window(usable, None), "recent": _window(recent, RECENT_DAYS),
            "z_bar": Z_BAR, "min_n": MIN_N}
