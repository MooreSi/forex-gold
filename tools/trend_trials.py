#!/usr/bin/env python3
"""docs/todo/031: daily trend following across 13 markets, on Dukascopy days.

    T1  12-month momentum          T2  1, 3 and 12-month blend
    T3  T2 on gold alone

Research only: downloads public daily candle files into its own cache and
reads them. No database, no orders. `verify --bridge` reads daily bars from
the local MT5 bridge to check each instrument code and divisor; nothing else
touches a broker.

Usage:
    .venv/bin/python -m tools.trend_trials download
    .venv/bin/python -m tools.trend_trials verify [--bridge http://127.0.0.1:9010]
    .venv/bin/python -m tools.trend_trials control [--runs 300]
    .venv/bin/python -m tools.trend_trials run [--out results.json]

`run` is executed once, after the cost table and `control` are recorded in the
spec. 2026 is never loaded: YEARS stops at 2025.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from backend.src.config import DATA_DIR
from backend.src.services.backtest import drift_trials as dt
from backend.src.services.backtest import trend_trials as tt
from backend.src.services.market.validation import deflated_sharpe
from backend.src.services.reversal_engine import historical_bars as hb
from tools import re_dukascopy_replay as duka

DEFAULT_CACHE = DATA_DIR / "research_dukascopy_candles"
YEARS = range(2003, 2026)
RATE_FILE = "FEDFUNDS.csv"
RATE_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=FEDFUNDS"

# name: Dukascopy code, price divisor, the broker's symbol, pays the policy
# rate when financing is charged, and `c`: the quoted spread as a fraction of
# price, measured from the demo bridge's ticks on 2026-12-21 and -22 (three
# one-hour windows a day: Asia, London, New York). Spec 031 section 7.
MARKETS = {
    "XAUUSD": ("XAUUSD", 1000.0, "XAUUSD", True, 0.0000594),
    "XAGUSD": ("XAGUSD", 1000.0, "XAGUSD", True, 0.0004986),
    "EURUSD": ("EURUSD", 100000.0, "EURUSD", False, 0.0001266),
    "GBPUSD": ("GBPUSD", 100000.0, "GBPUSD", False, 0.0001229),
    "USDJPY": ("USDJPY", 1000.0, "USDJPY", False, 0.0001145),
    "AUDUSD": ("AUDUSD", 100000.0, "AUDUSD", False, 0.0002253),
    "USDCAD": ("USDCAD", 100000.0, "USDCAD", False, 0.0000817),
    "USDCHF": ("USDCHF", 100000.0, "USDCHF", False, 0.0001619),
    "US500": ("USA500IDXUSD", 1000.0, "SP500", True, 0.0000491),
    "USTEC": ("USATECHIDXUSD", 1000.0, "NAS100", True, 0.0000300),
    "GER40": ("DEUIDXEUR", 1000.0, "GER40", True, 0.0000799),
    "JPN225": ("JPNIDXJPY", 1000.0, "Nikkei225", True, 0.0001895),
    "WTI": ("LIGHTCMDUSD", 1000.0, "USOUSD", True, 0.0003856),
}
TRIALS = {
    "T1": ("12-month momentum, all markets", tt.T1_LOOKBACKS, None),
    "T2": ("1/3/12-month blend, all markets", tt.T2_LOOKBACKS, None),
    "T3": ("1/3/12-month blend, gold alone", tt.T2_LOOKBACKS, tt.GOLD),
}


def costs(financing: bool = False) -> dict:
    """The judged cost is the spread alone (owner, 2026-12-25). `financing`
    adds the policy rate on metals, indices and oil: reported, not judged."""
    return {name: tt.Cost(c=m[4], pays_rate=financing and m[3]) for name, m in MARKETS.items()}


def load_series(root: Path, symbol: str, divisor: float) -> list[tuple[float, float]]:
    """(day, close) for every cached year in YEARS, oldest first."""
    out: list = []
    for year in YEARS:
        p = tt.year_path(root, symbol, year)
        if p.exists() and p.stat().st_size:
            out += tt.trading_days(tt.decode_days(p.read_bytes(), year, divisor))
    return out


def load_all(root: Path) -> dict:
    loaded = {name: load_series(root, m[0], m[1]) for name, m in MARKETS.items()}
    return {name: rows for name, rows in loaded.items() if rows}


def load_rates(root: Path) -> dict:
    """{(year, month): yearly rate as a fraction} from the cached FRED file."""
    with open(root / RATE_FILE, newline="") as fh:
        return {(int(r["observation_date"][:4]), int(r["observation_date"][5:7])):
                float(r["FEDFUNDS"]) / 100 for r in csv.DictReader(fh)}


def _fetch(url: str) -> Optional[bytes]:
    limited = 0
    for attempt in range(8):
        try:
            return duka.fetch(url)
        except hb.RateLimited as rl:
            limited += 1
            if limited > 5:
                raise OSError("rate limited five times in a row")
            time.sleep(rl.retry_after_s)
        except OSError:
            if attempt == 7:
                raise
            time.sleep(min(60, 2 ** (attempt + 1)))
    return None


def cmd_download(a) -> int:
    root = Path(a.cache)
    todo = [(m[0], y) for m in MARKETS.values() for y in YEARS
            if not tt.year_path(root, m[0], y).exists()]
    print(f"{len(todo)} year files to fetch into {root} ({a.pause}s pause)", flush=True)
    failed = []
    for i, (symbol, year) in enumerate(todo):
        try:
            body = _fetch(tt.year_url(symbol, year))
        except OSError as exc:
            failed.append((symbol, year, str(exc)))
            continue
        p = tt.year_path(root, symbol, year)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(body or b"")
        tmp.replace(p)
        print(f"  {i + 1}/{len(todo)} {symbol} {year}: {len(body or b'')} bytes", flush=True)
        time.sleep(a.pause)
    if not (root / RATE_FILE).exists():
        # certifi's bundle, as for Dukascopy: a stock python.org build has no CA store.
        with urllib.request.urlopen(RATE_URL, timeout=60, context=duka._SSL_CTX) as resp:
            (root / RATE_FILE).write_bytes(resp.read())
        print(f"  {RATE_FILE} saved")
    for symbol, year, msg in failed:
        print(f"  FAILED {symbol} {year}: {msg}")
    return 1 if failed else 0


def _broker_closes(bridge: str, symbol: str, year: int = 2025) -> dict:
    """{UTC date: close} from the bridge's daily bars. Read-only."""
    lo = datetime(year, 11, 1, tzinfo=timezone.utc).timestamp()
    url = f"{bridge}/candles_range?timeframe=D1&from={lo}&to={lo + 40 * 86400}&symbol={symbol}"
    with urllib.request.urlopen(url, timeout=60) as resp:
        body = json.load(resp)
    return {datetime.fromtimestamp(c["ts"], timezone.utc).date(): c["close"]
            for c in body.get("candles") or []}


def cmd_verify(a) -> int:
    root = Path(a.cache)
    bad = 0
    # 1. The year file against the minute files 018 verified, gold, all of 2019.
    year = dict(load_series_year(root, "XAUUSD", 1000.0, 2019))
    same = differ = stub = 0
    for day, bars in _minute_days(root, 2019):
        traded = [b for b in bars if b.volume > 0]
        if not traded or datetime.fromtimestamp(day, timezone.utc).weekday() > 4:
            continue
        if len({int(b.ts // 3600) for b in traded}) < 6:
            stub += day in year
            continue
        if day in year and abs(year[day] - traded[-1].close) < 1e-9:
            same += 1
        else:
            differ += 1
    print(f"XAUUSD 2019, year file vs minute files: {same} days agree, {differ} differ, "
          f"{stub} thin days (under 6 traded hours) the year file keeps")
    bad += differ > 0
    # 2. Every market: span, days, and its close against the broker's.
    for name, (code, div, broker, _rate, c) in MARKETS.items():
        rows = load_series(root, code, div)
        if not rows:
            print(f"{name:7s} {code}: NO DATA")
            bad += 1
            continue
        first, last = (datetime.fromtimestamp(rows[i][0], timezone.utc).date() for i in (0, -1))
        line = f"{name:7s} {code:14s} {first} to {last}  {len(rows)} days  spread {c * 1e4:.2f}bp"
        if a.bridge:
            theirs = _broker_closes(a.bridge, broker)
            ours = {datetime.fromtimestamp(t, timezone.utc).date(): c_ for t, c_ in rows[-60:]}
            both = sorted(set(theirs) & set(ours))
            # The broker's day ends at its own midnight, two or three hours
            # from UTC's, and its stamp can fall on the neighbouring date.
            day = timedelta(days=1)
            ok = [any(tt.same_price(ours[d], theirs[n]) for n in (d - day, d, d + day)
                      if n in theirs) for d in both]
            line += f"  vs {broker}: {sum(ok)}/{len(ok)} closes within 2% of a neighbouring day"
            if both:
                line += f" (e.g. {both[-1]}: {ours[both[-1]]:.5g} vs {theirs[both[-1]]:.5g})"
            # One wild day is not a wrong divisor; a wrong divisor misses every day.
            bad += sum(ok) < 0.9 * max(1, len(ok))
        bad += c <= 0
        print(line)
    return 1 if bad else 0


def load_series_year(root: Path, symbol: str, divisor: float, year: int):
    p = tt.year_path(root, symbol, year)
    return tt.trading_days(tt.decode_days(p.read_bytes(), year, divisor)) if p.exists() else []


def _minute_days(root: Path, year: int):
    for p in sorted((root / "XAUUSD" / str(year)).glob("*/*_BID_m1.bi5")):
        day = datetime(year, int(p.parent.name), int(p.name[:2]), tzinfo=timezone.utc).timestamp()
        if p.stat().st_size:
            yield day, dt.decode_candles(p.read_bytes(), day)


def _subset(series: dict, only: Optional[str]) -> tuple[dict, int]:
    return ({only: series[only]}, 1) if only else (series, tt.MIN_ACTIVE)


def cmd_control(a) -> int:
    """Random sides on the real dates must almost never pass the bar."""
    series, table = load_all(Path(a.cache)), costs()
    for key, (label, looks, only) in TRIALS.items():
        sub, floor = _subset(series, only)
        passed = 0
        for seed in range(a.runs):
            rng = random.Random(seed)
            v = tt.judge(sub, looks, table, None, floor,
                         flip=lambda path: tt.scramble(path, rng))
            passed += v["confirmed"]
        print(f"{key} {label}: {passed}/{a.runs} random-side runs confirmed "
              f"({100 * passed / a.runs:.1f}%)", flush=True)
    return 0


def _drawdown(rows: list) -> tuple[float, int]:
    """(deepest fall from a peak, longest run of days under a peak)."""
    peak = equity = worst = 0.0
    under = longest = 0
    for r in rows:
        equity += r["net"]
        if equity >= peak:
            peak, under = equity, 0
        else:
            under += 1
            worst, longest = min(worst, equity - peak), max(longest, under)
    return worst, longest


def _report(key: str, label: str, v: dict) -> dict:
    rows = v.pop("rows")
    months = tt.monthly(rows)
    vals = [x for _, x in months]
    n = len(vals)
    mean = sum(vals) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1))
    skew = sum(((x - mean) / sd) ** 3 for x in vals) / n
    kurt = sum(((x - mean) / sd) ** 4 for x in vals) / n
    dd, dd_days = _drawdown(rows)
    by_year: dict = {}
    for (y, _), x in months:
        by_year[y] = by_year.get(y, 0.0) + x
    years = (rows[-1]["ts"] - rows[0]["ts"]) / (365.25 * 86400)
    out = dict(v, trial=key, label=label,
               first_day=f"{datetime.fromtimestamp(rows[0]['ts'], timezone.utc):%Y-%m-%d}",
               last_day=f"{datetime.fromtimestamp(rows[-1]['ts'], timezone.utc):%Y-%m-%d}",
               net_per_year=sum(r["net"] for r in rows) / years,
               gross_per_year=sum(r["gross"] for r in rows) / years,
               gross_sharpe=tt.sharpe(tt.monthly(rows, "gross")),
               turnover_per_year=sum(r["turnover"] for r in rows) / years,
               changes_per_month=sum(1 for r in rows if r["turnover"] > 1e-9) / n,
               max_drawdown=dd, longest_drawdown_days=dd_days,
               deflated_sharpe=deflated_sharpe(mean / sd, n, tt.N_TRIALS, skew, kurt),
               by_year=by_year)
    return out


def _say(r: dict) -> None:
    c = r["checks"]
    mark = lambda k: "-" if k not in c else ("yes" if c[k] else "NO")
    print(f"\n{r['trial']} {r['label']}  [{r['first_day']} to {r['last_day']}, {r['months']} months]")
    print(f"  net {100 * r['net_per_year']:+.2f}% a year (gross {100 * r['gross_per_year']:+.2f}%), "
          f"Sharpe {r['sharpe']:+.2f} (gross {r['gross_sharpe']:+.2f}), t {r['t']:+.2f} "
          f"against {tt.T_BAR:.2f}")
    print(f"  halves {100 * r['first_half']:+.3f}% / {100 * r['second_half']:+.3f}% a month; "
          f"years up {r['years_positive']}/{r['years']}; doubled cost {100 * r['stress_mean']:+.3f}% a month")
    print(f"  worst drawdown {100 * r['max_drawdown']:.1f}% over up to {r['longest_drawdown_days']} "
          f"trading days under a peak; turnover {r['turnover_per_year']:.1f}x a year; "
          f"{r['changes_per_month']:.1f} days a month with a change; deflated Sharpe {r['deflated_sharpe']:.3f}")
    print("  checks: " + ", ".join(f"{k} {mark(k)}" for k in
                                   ("t", "halves", "stress", "years", "ex_gold", "ex_best", "beats_gold")))
    if "by_market" in r:
        print("  by market (net, total): " + ", ".join(
            f"{k} {100 * x:+.1f}%" for k, x in sorted(r["by_market"].items(), key=lambda kv: -kv[1])))
    print("  by year: " + ", ".join(f"{y} {100 * x:+.1f}" for y, x in sorted(r["by_year"].items())))
    print(f"  VERDICT: {'CONFIRMED' if r['confirmed'] else 'no edge'}")


def cmd_run(a) -> int:
    root = Path(a.cache)
    series = load_all(root)
    missing = sorted(set(MARKETS) - set(series))
    if missing or any(m[4] <= 0 for m in MARKETS.values()):
        print(f"REFUSED: missing data {missing} or an unmeasured spread. Run download and verify.")
        return 1
    out = {"judged": [], "with_financing": []}
    for financing in (False, True):
        table, rates = costs(financing), (load_rates(root) if financing else None)
        print("\n" + ("=== NOT JUDGED: the same trials with the policy rate charged on longs "
                      "and paid on shorts (metals, indices, oil) ===" if financing else
                      "=== JUDGED: spread only (spec 031, Amendment 1) ==="))
        for key, (label, looks, only) in TRIALS.items():
            sub, floor = _subset(series, only)
            r = _report(key, label, tt.judge(sub, looks, table, rates, floor))
            out["with_financing" if financing else "judged"].append(r)
            _say(r)
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("download", cmd_download), ("verify", cmd_verify),
                     ("control", cmd_control), ("run", cmd_run)):
        p = sub.add_parser(name)
        p.add_argument("--cache", default=str(DEFAULT_CACHE))
        p.set_defaults(fn=fn)
        if name == "download":
            p.add_argument("--pause", type=float, default=1.5)
        if name == "verify":
            p.add_argument("--bridge", default="")
        if name == "control":
            p.add_argument("--runs", type=int, default=300)
        if name == "run":
            p.add_argument("--out", default="")
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
