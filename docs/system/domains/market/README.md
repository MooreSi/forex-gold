# Market structure

**Living file -- update when this domain teaches you something.**
Covers: `backend/src/services/market/`.

## What it is

Pure market-structure primitives shared by every engine. Nothing here
reaches the database or the broker: these are functions over candles and
ticks, which is what makes them equally usable live, in a backtest, and in
an offline study.

The domain was created on 2026-09-11 building
[docs/todo/reversal-engine/200](../../../todo/reversal-engine/200-what-a-professional-desk-would-add.md).
Before it, the only structural analysis in the app lived inside one
engine's `level_detector` and `ict_patterns`, so nothing else could use it
and nothing could be measured against anything else.

## Where the code lives

- `price_path.py` -- a trade's real path as `(ts, high, low)` points, from ticks or bars, plus excursion
- `exit_replay.py` -- what a different exit rule would have returned on that path
- `barrier_fit.py` -- stop and target fitted to the excursion distribution; expectancy sweeps with bootstrap intervals and a chronological holdout
- `liquidity_map.py` -- previous day/week levels, daily and weekly opens, initial balance, session VWAP, POC and value area
- `vwap.py`, `volume_profile.py` -- the two reference-price calculations behind those levels
- `entry_trigger.py` -- rejection, deceleration, sweep-and-reclaim confirmation at a level
- `order_flow.py` -- feed capability probe, cumulative delta (measured or tick-rule), spread dynamics
- `correlation.py` -- cross-asset correlation and a correlation-aware exposure number
- `validation.py` -- purged/embargoed k-fold, walk-forward, deflated Sharpe, probability of backtest overfitting, uniqueness weights
- `bar_clock.py` -- the bridge's bars as an engine should read them: closed, and stamped in UTC (see below)
- `sessions.py`, `levels.py`, `indicators.py`, `macro_context.py`, `news_window.py` -- arrived 2026-09-14 from the deleted Bounce engine (see below)

## Five modules arrived from a deleted engine (2026-09-14)

`sessions.py`, `levels.py`, `indicators.py`, `macro_context.py` and
`news_window.py` were written inside `services/test_signal/` (the Bounce
engine) and were imported from there, across the package boundary, by the
Breakout and Reversal engines. When Bounce was deleted
(`docs/todo/bugs/046`) they moved here rather than dying with it.

They fit the domain's definition and always did: candles or a symbol in, a
number or a word out. Two things about them are worth knowing:

- **`macro_context.py` and `news_window.py` reach the network** (yfinance,
  Forex Factory). That is the one place this domain's "pure functions over
  candles" description does not hold literally. Both cache, both fall back to
  a hardcoded answer, and neither raises -- a signal must still be generated
  with the wire down.
- **`sessions.session_quality` used to read an adaptive parameter** out of the
  Bounce engine's database. It no longer reads anything: the value that store
  actually held is now the constant `ASIAN_SESSION_QUALITY = "low"`, with the
  history in the module docstring. `docs/todo/bugs/045`.

**Which trade management actually works**, and the two backtest bugs that
had to be fixed before the question could be asked honestly, are in
[030-what-actually-manages-a-trade-well.md](030-what-actually-manages-a-trade-well.md).
It supersedes 020's conclusions about templates. Headline: the backtest filled
at the zone MIDPOINT and so scored 135 of 283 real losses as wins; with that
fixed, sizing the stop from live volatility beats every fixed template, and
the trail must NOT be scaled the same way.

**What the sessions actually do** — 8.5 years of XAUUSD H1 measured against
these boundaries — is in
[020-xauusd-session-behaviour.md](020-xauusd-session-behaviour.md), together
with two timestamp gotchas that bite anything joining bridge history to stored
data. Headline: the overlap carries ~2x any other hour's volatility and posts
the day's biggest range on 61-78% of days in every year measured; direction does
not carry from one session to the next (49-50%, a coin flip); and these
fixed-UTC boundaries run an hour late from April to October.

`sessions.get_session` is **one of four disagreeing definitions** of a trading
session in this app (the others are in `reversal_engine/level_detector`,
`dpm/engine` and `channels/strategy_ai`). Moving it here did not reconcile
them and deliberately did not pre-empt `docs/todo/bugs/057`.

## Constraints

- **Pure.** No DB, no broker, no clock. A function here that needed `time.time()` would be untestable against history, which is the entire point of the domain.
- **A missing measurement is `None`, never `0.0`.** Excursion with no tick coverage, correlation of a flat series, cost with no tick to price it: each returns None. Zero is a claim, and every average downstream would silently absorb it.
- **Side of the book matters.** A long is closed at the bid and a short at the ask. `price_path` walks the correct side; using the mid understates every trade's adverse excursion by half the spread, in the same direction every time.
- **Bars are ambiguous, ticks are not.** `is_ambiguous` marks a bar point; `exit_replay` resolves those stop-first, matching `backtest/template_simulator`.

## Known things

- **The broker's tick stream carries no trade side, probably.** `mt5_bridge` requests `COPY_TICKS_ALL` and, since 2026-09-11, passes `flags`, `last` and `volume` through. Whether this Vantage feed actually populates them is unmeasured -- `order_flow.probe_feed` answers it in one call, and nothing should be built on delta until it has.
- **Tick volume is a count of quote changes, not size.** Volume profile and VWAP say so through `volume_is_proxy`.
  No better code fixes this: the feed carries no Last, so no trade side
  exists to read. The only route to measured flow is a lit venue's own
  data (CME GC futures) — off by default behind `re_cme_context_enabled`
  and connected to nothing, pending a measurement of whether it predicts anything
  (`docs/simon-handover/039-cme-futures-context-is-free-is-it-worth-building.md`).
- **PBO comes out high on noise, not at 0.5.** In a finite sample the in-sample and out-of-sample halves partition the same draws, so a configuration that won in sample by luck gives that luck back on the complement. Measured at 0.85 on a 20-configuration noise fixture. Read the direction, not the digit.

- **Gold positioning sources (docs/todo/024, verified 2026-10-20).** COT: CFTC Socrata dataset `72hh-3qpy` (Disaggregated Futures Only), COMEX gold is `cftc_contract_market_code = '088691'`, managed money is `m_money_positions_long_all` / `_short_all`. Report dated Tuesday, published Friday. GLD: `api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en` is an xlsx (sheet "US GLD Historical Archive", dates as `dd-Mon-yyyy` strings, column "Tonnes of Gold"); the old `GLD_US_archive_EN.csv` path redirects to the bar-list PDF, and yfinance's `get_shares_full("GLD")` returns None. `market/positioning.py` reads it with `zipfile` + ElementTree and finds the column by header name. Display only; cached in `DATA_DIR/positioning.json`.

## Open questions

- The liquidity-map level types (`pdh`, `pwl`, `vwap`, `poc`, …) carry a provisional strength of 2 and inherit `score_level`'s 0.50 default for unknown types. Their real weights need the per-type attribution in `reversal_engine/attribution.py` over enough closed trades, and should not be raised before that.
- `correlation.effective_exposure` assumes an unmeasured pair is perfectly correlated. That is deliberately conservative and it has never been calibrated against this account's actual multi-instrument behaviour, because the account has never held one.

- **The trading sessions have ONE definition** (2026-10-07, bugs/057):
  `backend/src/utils/sessions.py`. asian 00:00-06:59 UTC, london 07:00-11:59,
  overlap 12:00-15:59, ny 16:00-20:59, off 21:00-23:59. The Trading Markets
  gate refuses "off" whatever the buttons say. Do not write another hour
  mapping: call `session_for_hour`. The weekend is separate
  (`dpm.engine.is_weekly_market_closed`, `market.sessions.get_session`). The
  test suite pins the clock (`tools/testing/fixed_clock.py`); a test about
  the boundaries must drive `detect_session_unpinned`.

## The bridge's bars: the last one is forming, every stamp is broker time (2026-10-17)

`/candles` is MT5 `copy_rates_from_pos(symbol, tf, 0, count)`. Position 0 is
the bar still forming and it comes **last**: its close is the live price. And
every stamp is broker time (New York 17:00 = 00:00, UTC+3 in the US summer,
UTC+2 in its winter) written as a UTC epoch; measured 2026-10-17, Friday's last
H1 bar read 23:00 against a 21:00 UTC close. `/candles_range` is the one path
the bridge converts to UTC itself. `bar_clock` measures the offset each cycle
from the tick (MT5 `tick.time`, same clock), refuses a tick 30 minutes stale or
from more than a minute in the future, and gives `utc_stamped` / `utc_closed`.
`measured_offset_s` also checks the tick against the newest short-timeframe
bar and refuses when they disagree: a tick the client stamped with its own
clock (the fallback when the bridge sends none) reads "no offset" against bars
three hours ahead, and `utc_closed` would then call every recent bar unclosed.
Breakout (`signal_generator.cycle_candles`) and Reversal (`cycle_setup.utc_h1`)
use it; Trend PA drops the forming bar and reads the offset off it
(`trend_pa.service.broker_offset`). **Any new reader of an hour from a bar
stamp, or of how a bar closed, must go through one of these.** What it cost
before is in the engines README, "The signal generator review".

## Dukascopy serves coarser candle files too (2026-12-25, docs/todo/031)

Besides the daily file of minutes that spec 018 verified, the same host serves
`<CODE>/<year>/<month0>/BID_candles_hour_1.bi5` (a month of hours) and
`<CODE>/<year>/BID_candles_day_1.bi5` (a year of days). Same 24-byte record
(seconds, OPEN, CLOSE, LOW, HIGH, volume); the seconds count from the start of
the month or the year. Checked on gold, 2019-01-02: all four prices equal the
minute-built day. Sunday's short session is its own daily record, so a daily
reader keeps Monday to Friday and lets Sunday's move land in Monday's return.

- **Index and commodity codes are not the broker's names.** US 500 is
  `USA500IDXUSD`; the broker calls it `SP500`, and Japan 225 `Nikkei225`
  (`JP225` answers 503). The divisor is per instrument: 1000 for metals,
  indices and yen pairs, 100000 for the other pairs.
- **The host throttles with HTTP 503 and a 107-byte body, not 429.** On
  2026-12-25 most requests were refused that way and a year file took about
  two minutes with backoff. A 503 is not "no such instrument".
- **Every spread on the account can be measured without placing anything:**
  the bridge's `/ticks?from=&to=&symbol=` returns bid and ask for any symbol
  the broker offers, one day at most per call.
- `tools/refactor_audit`'s undefined-name scan does not follow a walrus inside
  a comprehension's condition: it reports the bound name as undefined.

## Daily trend following, measured (2026-12-25, docs/todo/031)

Thirteen markets (gold, silver, six FX majors, four indices, WTI), Dukascopy
days 2003-2025, sized to equal volatility, a full day of lag, the account's
measured spread charged. Pre-registered; run once.

| Trial | Net a year | Sharpe | t (bar 2.13) | Worst drawdown |
|---|---|---|---|---|
| 12-month momentum, 13 markets | +1.72% | 0.31 | +1.44 | -12.5% |
| 1/3/12-month blend, 13 markets | +1.28% | 0.30 | +1.38 | -12.2% |
| Blend, gold alone | +3.76% | 0.43 | +2.02 | -27.0% |

**No edge by the bar.** All three are positive after costs in both halves and
with the spread doubled, which nothing else measured here has been, but 21
years cannot prove a Sharpe of 0.3. The portfolios did not beat gold alone,
and gold is the one market that had been looked at before. Spread costs 0.11%
a year; overnight swap was not charged (the owner reports none) and a version
with the policy rate charged is weaker on every line. Code:
`backtest/trend_trials.py`, `tools/trend_trials.py`. Nothing trades from it.
