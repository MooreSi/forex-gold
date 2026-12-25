"""Daily trend following across several markets, and the bar it is judged by.

docs/todo/031, pre-registered before any of this ran. Pure: daily closes in,
daily portfolio returns and a verdict out. No broker, no database, no clock,
no socket.

    T1  sign of the 252-day return, every market
    T2  mean of the signs of the 21, 63 and 252-day returns, every market
    T3  T2 on XAUUSD alone

THE RULES, in the order a day is worked out:

  signal   from a market's own closes, once it has WARMUP trading days.
  size     min(MAX_LEVERAGE, VOL_TARGET / vol) / N. `vol` is the annualised
           standard deviation of the last VOL_DAYS log returns and N the
           number of markets with a signal. Sizes are set on the first
           trading day of a month and held; a change of signal applies at once.
  lag      the weight decided at the close of day t earns day t+LAG. Nothing
           is traded on the bar that produced its signal.
  cost     a change of weight pays |change| x c / 2 (c is the spread as a
           fraction of price, so a flip pays one round trip), a held weight
           pays m a year, and a market that `pays_rate` pays the policy rate
           when long and receives it when short.

THE YEAR FILE (checked 2026-12-25 against the minute files for 2019-01-02):
`<SYMBOL>/<year>/BID_candles_day_1.bi5`, LZMA, the same 24-byte record as
`drift_trials`: uint32 seconds from 1 January UTC, then OPEN, CLOSE, LOW, HIGH
as uint32 over the instrument's divisor, then float32 volume.
"""
from __future__ import annotations

import lzma
import math
import statistics
import struct
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Callable, Mapping, NamedTuple, Optional, Sequence

from backend.src.services.reversal_engine.entry_study import Bar

N_TRIALS = 3
# One-sided Bonferroni at 5% for the three pre-registered trials.
T_BAR = NormalDist().inv_cdf(1 - 0.05 / N_TRIALS)
T1_LOOKBACKS = (252,)
T2_LOOKBACKS = (21, 63, 252)
GOLD = "XAUUSD"
WARMUP = 312
VOL_DAYS = 60
VOL_TARGET = 0.10
MAX_LEVERAGE = 3.0
MIN_ACTIVE = 4
LAG = 2
STRESS = 2.0

_REC = struct.Struct(">IIIIIf")
_BASE_URL = "https://datafeed.dukascopy.com/datafeed"

Path_ = Sequence[Optional[float]]
Months = Sequence[tuple[tuple[int, int], float]]


class Cost(NamedTuple):
    """What one market costs. `c`: round trip as a fraction of price. `m`: the
    broker's yearly markup on a held position. `pays_rate`: longs pay and
    shorts receive the policy rate (metals, indices, oil; not FX pairs)."""
    c: float
    m: float = 0.0
    pays_rate: bool = False


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


# ── the data ────────────────────────────────────────────────────────────────

def year_url(symbol: str, year: int) -> str:
    return f"{_BASE_URL}/{symbol}/{year}/BID_candles_day_1.bi5"


def year_path(root: Path, symbol: str, year: int) -> Path:
    return Path(root) / symbol / f"{year}_BID_d1.bi5"


def decode_days(blob: bytes, year: int, divisor: float) -> list[Bar]:
    """Every daily record in a year file, weekends and empty days included."""
    if not blob:
        return []
    raw = lzma.decompress(blob)
    start = datetime(year, 1, 1, tzinfo=timezone.utc).timestamp()
    out = []
    for i in range(0, len(raw) - len(raw) % _REC.size, _REC.size):
        sec, o, c, lo, hi, vol = _REC.unpack_from(raw, i)
        out.append(Bar(start + sec, o / divisor, hi / divisor, lo / divisor,
                       c / divisor, float(vol)))
    return out


def trading_days(days: Sequence[Bar]) -> list[tuple[float, float]]:
    """(day, close) for Monday to Friday days that traded. Sunday's short
    session is not a day: its move lands in Monday's close-to-close return."""
    return [(b.ts, b.close) for b in days if _utc(b.ts).weekday() < 5 and b.volume > 0]


def same_price(a: float, b: float, tol: float = 0.02) -> bool:
    """Two vendors' closes for one day agree. A wrong instrument code or
    divisor is out by far more than `tol`."""
    return b > 0 and abs(a / b - 1) <= tol


# ── signal and size ─────────────────────────────────────────────────────────

def signal_path(closes: Sequence[float], lookbacks: Sequence[int]) -> list[Optional[float]]:
    """The signal at each close: the mean sign of the return over each
    lookback. None until the market has WARMUP trading days behind it."""
    out: list[Optional[float]] = []
    for k, c in enumerate(closes):
        if k < WARMUP:
            out.append(None)
            continue
        signs = [(c > closes[k - n]) - (c < closes[k - n]) for n in lookbacks]
        out.append(sum(signs) / len(signs))
    return out


def _vol_path(closes: Sequence[float]) -> list[Optional[float]]:
    """Annualised sample standard deviation of the VOL_DAYS returns ending at
    each close. Running sums, so a 23-year series is one pass."""
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    out: list[Optional[float]] = [None] * min(len(closes), VOL_DAYS)
    s1 = s2 = 0.0
    for k, r in enumerate(rets, start=1):
        s1, s2 = s1 + r, s2 + r * r
        if k > VOL_DAYS:
            old = rets[k - VOL_DAYS - 1]
            s1, s2 = s1 - old, s2 - old * old
        if k >= VOL_DAYS:
            var = max(0.0, s2 - s1 * s1 / VOL_DAYS) / (VOL_DAYS - 1)
            out.append(math.sqrt(var * 252))
    return out


def scramble(path: Path_, rng) -> list[Optional[float]]:
    """The control's signal: the same sizes on the same dates, with the side
    redrawn at random each time the real signal changed."""
    out: list[Optional[float]] = []
    flip, prev = 1, object()
    for s in path:
        if s is None:
            out.append(None)
            continue
        if s != prev:
            flip, prev = rng.choice((1, -1)), s
        out.append(s * flip)
    return out


# ── the portfolio ───────────────────────────────────────────────────────────

def _on_calendar(cal: Sequence[float], rows: Sequence[tuple[float, float]], path: Path_):
    """A market's return, signal and volatility on every portfolio day. A day
    it did not trade has no return and keeps its last signal."""
    closes = [c for _, c in rows]
    vols = _vol_path(closes)
    ret, sig, vol = [], [], []
    j, last = 0, None
    for ts in cal:
        r = 0.0
        if j < len(rows) and rows[j][0] == ts:
            if j:
                r = math.log(closes[j] / closes[j - 1])
            last, j = j, j + 1
        ret.append(r)
        sig.append(None if last is None else path[last])
        vol.append(None if last is None else vols[last])
    return ret, sig, vol


def _decide(cal, state, names) -> list[tuple[dict, int]]:
    """The weights chosen at each day's close, and how many markets had a signal."""
    scale: dict = {}
    out, month = [], None
    for i, ts in enumerate(cal):
        d = _utc(ts)
        new_month, month = (d.year, d.month) != month, (d.year, d.month)
        active = [n for n in names if state[n][1][i] is not None and state[n][2][i] is not None]
        for n in active:
            if new_month or n not in scale:
                v = state[n][2][i]
                scale[n] = (min(MAX_LEVERAGE, VOL_TARGET / v) if v > 0 else MAX_LEVERAGE) / len(active)
        out.append(({n: state[n][1][i] * scale[n] for n in active}, len(active)))
    return out


def portfolio(series: Mapping[str, Sequence[tuple[float, float]]], paths: Mapping[str, Path_],
              costs: Mapping[str, Cost], rates: Optional[Mapping[tuple[int, int], float]] = None,
              min_active: int = MIN_ACTIVE, cost_mult: float = 1.0) -> list[dict]:
    """One row per portfolio day: `gross`, `net`, the held weights `w`, each
    market's net contribution `by`, and `turnover`. A day whose weights were
    decided with fewer than `min_active` markets is not a portfolio day."""
    names = sorted(series)
    cal = sorted({ts for rows in series.values() for ts, _ in rows})
    state = {n: _on_calendar(cal, series[n], paths[n]) for n in names}
    decided = _decide(cal, state, names)
    rows, held = [], {}
    for i in range(LAG, len(cal)):
        w, n_active = decided[i - LAG]
        if n_active < min_active:
            held = {}
            continue
        d = _utc(cal[i])
        rate = (rates or {}).get((d.year, d.month), 0.0)
        gross = turnover = 0.0
        by = {}
        for n in sorted(set(w) | set(held)):
            now, before, cost = w.get(n, 0.0), held.get(n, 0.0), costs[n]
            g = now * state[n][0][i]
            fee = abs(now - before) * cost.c * cost_mult / 2
            fee += abs(now) * cost.m * cost_mult / 252
            if cost.pays_rate:
                fee += now * rate / 252
            gross, turnover = gross + g, turnover + abs(now - before)
            by[n] = g - fee
        rows.append({"ts": cal[i], "gross": gross, "net": sum(by.values()), "n": n_active,
                     "w": dict(w), "by": by, "turnover": turnover})
        held = w
    return rows


def run(series, lookbacks: Sequence[int], costs, rates=None, min_active: int = MIN_ACTIVE,
        cost_mult: float = 1.0, flip: Optional[Callable[[Path_], Path_]] = None) -> list[dict]:
    """`portfolio` on each market's own signal. `flip` rewrites a signal path
    before it is traded (the control)."""
    paths = {}
    for name, rows in series.items():
        path = signal_path([c for _, c in rows], lookbacks)
        paths[name] = flip(path) if flip else path
    return portfolio(series, paths, costs, rates, min_active, cost_mult)


# ── the bar ─────────────────────────────────────────────────────────────────

def monthly(rows: Sequence[dict], key: str = "net") -> list[tuple[tuple[int, int], float]]:
    out: dict = {}
    for r in rows:
        d = _utc(r["ts"])
        out[(d.year, d.month)] = out.get((d.year, d.month), 0.0) + r[key]
    return sorted(out.items())


def _mean(months: Months) -> float:
    return statistics.fmean(v for _, v in months) if months else 0.0


def sharpe(months: Months) -> Optional[float]:
    """Annualised, from monthly returns. None when it cannot be measured."""
    vals = [v for _, v in months]
    if len(vals) < 2 or statistics.stdev(vals) == 0:
        return None
    return statistics.fmean(vals) / statistics.stdev(vals) * math.sqrt(12)


def t_stat(months: Months) -> Optional[float]:
    s = sharpe(months)
    return None if s is None else s / math.sqrt(12) * math.sqrt(len(months))


def _years_positive(months: Months) -> tuple[int, int]:
    """(years that gained, complete calendar years)."""
    by_year: dict = {}
    for (y, _), v in months:
        by_year.setdefault(y, []).append(v)
    full = [sum(v) for v in by_year.values() if len(v) == 12]
    return sum(1 for v in full if v > 0), len(full)


def verdict(net: Months, stress: Months, ex_gold: Optional[Months] = None,
            ex_best: Optional[Months] = None, gold_only: Optional[Months] = None) -> dict:
    """Spec 031, "The bar". Confirmed needs every check. The last three apply
    to a portfolio only and are left out when their series is not given."""
    half = len(net) // 2
    up, full = _years_positive(net)
    t = t_stat(net)
    checks = {
        "t": t is not None and t >= T_BAR,
        "halves": half > 0 and _mean(net[:half]) > 0 and _mean(net[half:]) > 0,
        "stress": _mean(stress) > 0,
        "years": full > 0 and up > full / 2,
    }
    if ex_gold is not None:
        checks["ex_gold"] = _mean(ex_gold) > 0
    if ex_best is not None:
        checks["ex_best"] = _mean(ex_best) > 0
    gold_sharpe = None
    if gold_only is not None:
        span = {ym for ym, _ in gold_only}
        common = [(ym, v) for ym, v in net if ym in span]
        ours, gold_sharpe = sharpe(common), sharpe([(ym, v) for ym, v in gold_only
                                                    if ym in {k for k, _ in common}])
        checks["beats_gold"] = ours is not None and gold_sharpe is not None and ours > gold_sharpe
    return {"confirmed": all(checks.values()), "checks": checks, "t": t, "mean": _mean(net),
            "sharpe": sharpe(net), "months": len(net), "years_positive": up, "years": full,
            "first_half": _mean(net[:half]), "second_half": _mean(net[half:]),
            "stress_mean": _mean(stress), "gold_sharpe": gold_sharpe}


def judge(series, lookbacks: Sequence[int], costs, rates=None, min_active: int = MIN_ACTIVE,
          flip: Optional[Callable[[Path_], Path_]] = None) -> dict:
    """Run one trial and every run its verdict needs. A portfolio (more than
    one market) is also run without gold, without its best market, and as
    gold alone on the T2 signal."""
    def months(sub, floor, mult=1.0, looks=lookbacks):
        return monthly(run(sub, looks, costs, rates, floor, mult, flip))

    base = run(series, lookbacks, costs, rates, min_active, 1.0, flip)
    net, stress = monthly(base), months(series, min_active, STRESS)
    if len(series) == 1:
        out = verdict(net, stress)
    else:
        total: dict = {}
        for r in base:
            for name, v in r["by"].items():
                total[name] = total.get(name, 0.0) + v
        best = max(total, key=total.get) if total else None
        without = lambda name: {k: v for k, v in series.items() if k != name}
        out = verdict(
            net, stress,
            ex_gold=months(without(GOLD), min_active) if GOLD in series else None,
            ex_best=months(without(best), min_active) if best else None,
            gold_only=months({GOLD: series[GOLD]}, 1, 1.0, T2_LOOKBACKS) if GOLD in series else None)
        out["best"], out["by_market"] = best, total
    out["rows"] = base
    return out
