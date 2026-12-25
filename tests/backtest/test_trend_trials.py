"""Daily trend following across markets (docs/todo/031).

Pure and offline. Pinned, each from the spec and not from the code: the yearly
candle decoder, the signal and its warm-up, the one full day of lag, the
monthly volatility resize, the 3x cap and the four-market floor, what a flip
and a hold cost, who pays interest, every condition of the bar on its own,
both controls, and that 2026 is never read.
"""
import lzma
import math
import statistics
import struct
from datetime import datetime, timedelta, timezone

import pytest

from backend.src.services.backtest import trend_trials as tt
from backend.src.services.reversal_engine.entry_study import Bar
from tools import trend_trials as runner

FREE = tt.Cost(c=0.0)


def _weekdays(n, start=(2010, 1, 4)):
    """`n` consecutive Monday-to-Friday UTC midnights."""
    d, out = datetime(*start, tzinfo=timezone.utc), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.timestamp())
        d += timedelta(days=1)
    return out


def _series(returns, start=(2010, 1, 4), first=100.0):
    """(ts, close) rows whose daily log returns are `returns`."""
    closes = [first]
    for r in returns:
        closes.append(closes[-1] * math.exp(r))
    return list(zip(_weekdays(len(closes), start), closes))


def _wiggle(n, size=0.01):
    """Alternating +size / -size: a known volatility and no net drift."""
    return [size if i % 2 == 0 else -size for i in range(n)]


def _scale(size=0.01):
    """The spec's size for one market alone: min(3, 10% / annualised vol)."""
    vol = statistics.stdev(_wiggle(tt.VOL_DAYS, size)) * math.sqrt(252)
    return min(3.0, 0.10 / vol)


def _path(n, first, value=1.0):
    return [None] * first + [value] * (n - first)


def _blob(records):
    return lzma.compress(b"".join(struct.pack(">IIIIIf", *r) for r in records))


class TestYearFile:
    def test_url_is_the_yearly_daily_candle_file(self):
        assert tt.year_url("XAUUSD", 2019) == (
            "https://datafeed.dukascopy.com/datafeed/XAUUSD/2019/BID_candles_day_1.bi5")

    def test_fields_are_open_close_low_high_and_seconds_count_from_new_year(self):
        blob = _blob([(86400, 1281118, 1285815, 1278625, 1290148, 37.5)])
        jan2 = datetime(2019, 1, 2, tzinfo=timezone.utc).timestamp()
        assert tt.decode_days(blob, 2019, 1000.0) == [
            Bar(jan2, 1281.118, 1290.148, 1278.625, 1285.815, 37.5)]

    def test_the_divisor_is_the_instruments_own(self):
        blob = _blob([(0, 112176, 112381, 112073, 112688, 5.0)])
        assert tt.decode_days(blob, 2025, 100000.0)[0].close == pytest.approx(1.12381)

    def test_an_empty_body_is_no_days(self):
        assert tt.decode_days(b"", 2019, 1000.0) == []


class TestTradingDays:
    def test_weekends_and_days_with_no_volume_are_not_trading_days(self):
        fri, sat, sun, mon, tue = (
            datetime(2019, 1, d, tzinfo=timezone.utc).timestamp() for d in (4, 5, 6, 7, 8))
        days = [Bar(fri, 1, 1, 1, 10.0, 5.0), Bar(sat, 1, 1, 1, 11.0, 5.0),
                Bar(sun, 1, 1, 1, 12.0, 5.0), Bar(mon, 1, 1, 1, 13.0, 0.0),
                Bar(tue, 1, 1, 1, 14.0, 5.0)]
        assert tt.trading_days(days) == [(fri, 10.0), (tue, 14.0)]


class TestSamePrice:
    def test_a_close_within_two_percent_is_the_same_instrument(self):
        assert tt.same_price(4012.5, 4030.0) is True

    def test_a_wrong_divisor_is_off_by_a_power_of_ten(self):
        assert tt.same_price(40125.0, 4030.0) is False


class TestSignal:
    def test_no_signal_until_312_trading_days_of_history(self):
        closes = [100.0 + i for i in range(312)]
        assert tt.signal_path(closes, (252,)) == [None] * 312

    def test_the_313th_close_has_the_first_signal(self):
        closes = [100.0 + i for i in range(313)]
        assert tt.signal_path(closes, (252,))[-1] == 1.0

    def test_a_fall_over_252_days_is_short(self):
        closes = [1000.0 - i for i in range(320)]
        assert tt.signal_path(closes, (252,))[-1] == -1.0

    def test_twelve_month_signal_ignores_a_one_month_dip(self):
        closes = [100.0 + i for i in range(300)] + [399.0 - 0.5 * i for i in range(1, 31)]
        assert tt.signal_path(closes, (252,))[-1] == 1.0

    def test_the_blend_is_the_mean_of_the_three_signs(self):
        # Up over 63 and 252 days, down over the last 21.
        closes = [100.0 + i for i in range(300)] + [399.0 - 0.5 * i for i in range(1, 31)]
        assert tt.signal_path(closes, (21, 63, 252))[-1] == pytest.approx(1 / 3)


class TestLag:
    def test_a_weight_set_at_the_close_of_day_t_first_earns_on_day_t_plus_2(self):
        rets = _wiggle(100)
        series = {"XAUUSD": _series(rets)}
        k = 70
        rows = tt.portfolio(series, {"XAUUSD": _path(101, k)}, {"XAUUSD": FREE},
                            min_active=1)
        ts = [t for t, _ in series["XAUUSD"]]
        assert rows[0]["ts"] == ts[k + 2]
        assert rows[0]["gross"] == pytest.approx(_scale() * rets[k + 1])

    def test_appending_later_bars_never_changes_an_earlier_day(self):
        rets = [0.004 * math.sin(i / 9.0) + (0.006 if i % 3 else -0.011) for i in range(700)]
        short = {"XAUUSD": _series(rets[:650])}
        longer = {"XAUUSD": _series(rets)}
        costs = {"XAUUSD": tt.Cost(c=0.0002)}
        a = tt.run(short, (21, 63, 252), costs, min_active=1)
        b = tt.run(longer, (21, 63, 252), costs, min_active=1)
        assert len(a) > 300
        assert [(r["ts"], r["net"]) for r in b[:len(a)]] == [(r["ts"], r["net"]) for r in a]


class TestSize:
    def test_the_weight_is_ten_percent_over_volatility(self):
        series = {"XAUUSD": _series(_wiggle(100))}
        rows = tt.portfolio(series, {"XAUUSD": _path(101, 70)}, {"XAUUSD": FREE}, min_active=1)
        assert rows[0]["w"]["XAUUSD"] == pytest.approx(_scale())

    def test_a_very_quiet_market_is_capped_at_three_times(self):
        series = {"XAUUSD": _series(_wiggle(100, size=0.0002))}
        rows = tt.portfolio(series, {"XAUUSD": _path(101, 70)}, {"XAUUSD": FREE}, min_active=1)
        assert rows[0]["w"]["XAUUSD"] == pytest.approx(3.0)

    def test_the_weight_is_shared_across_the_markets_with_a_signal(self):
        names = ["A", "B", "C", "D"]
        series = {n: _series(_wiggle(100)) for n in names}
        rows = tt.portfolio(series, {n: _path(101, 70) for n in names},
                            {n: FREE for n in names})
        assert rows[0]["w"]["A"] == pytest.approx(_scale() / 4)

    def test_three_markets_are_not_a_portfolio(self):
        names = ["A", "B", "C"]
        series = {n: _series(_wiggle(100)) for n in names}
        rows = tt.portfolio(series, {n: _path(101, 70) for n in names},
                            {n: FREE for n in names})
        assert rows == []

    def test_volatility_resizes_only_on_the_months_first_trading_day(self):
        # Quiet to 20 Jan 2011, then six times as volatile.
        days = _weekdays(400)
        change = days.index(datetime(2011, 1, 20, tzinfo=timezone.utc).timestamp())
        feb1 = days.index(datetime(2011, 2, 1, tzinfo=timezone.utc).timestamp())
        rets = _wiggle(change) + _wiggle(399 - change, size=0.06)
        series = {"XAUUSD": _series(rets)}
        rows = tt.portfolio(series, {"XAUUSD": _path(400, 70)}, {"XAUUSD": FREE},
                            min_active=1)
        w = {r["ts"]: r["w"]["XAUUSD"] for r in rows}
        assert w[days[feb1 + 1]] == pytest.approx(_scale())        # still January's size
        assert w[days[feb1 + 2]] < 0.5 * _scale()                  # 1 Feb's, after the lag


class TestCosts:
    def _flip(self, cost, rates=None):
        """Long from day 70, short from day 80, one market, same month's size."""
        series = {"XAUUSD": _series(_wiggle(100), start=(2010, 1, 4))}
        path = [None] * 70 + [1.0] * 10 + [-1.0] * 21
        rows = tt.portfolio(series, {"XAUUSD": path}, {"XAUUSD": cost},
                            rates=rates, min_active=1)
        return rows

    def test_opening_a_position_pays_half_a_round_trip(self):
        rows = self._flip(tt.Cost(c=0.001))
        assert rows[0]["gross"] - rows[0]["net"] == pytest.approx(_scale() * 0.001 / 2)

    def test_holding_a_position_pays_no_spread(self):
        rows = self._flip(tt.Cost(c=0.001))
        assert rows[3]["gross"] - rows[3]["net"] == pytest.approx(0.0, abs=1e-12)

    def test_a_flip_pays_one_full_round_trip(self):
        rows = self._flip(tt.Cost(c=0.001))
        assert rows[10]["w"]["XAUUSD"] == pytest.approx(-_scale())
        assert rows[10]["gross"] - rows[10]["net"] == pytest.approx(_scale() * 0.001)

    def test_the_broker_markup_is_paid_every_day_held(self):
        rows = self._flip(tt.Cost(c=0.0, m=0.0252))
        assert rows[3]["gross"] - rows[3]["net"] == pytest.approx(_scale() * 0.0001)

    def test_the_stress_run_doubles_the_spread(self):
        series = {"XAUUSD": _series(_wiggle(100))}
        rows = tt.portfolio(series, {"XAUUSD": _path(101, 70)}, {"XAUUSD": tt.Cost(c=0.001)},
                            min_active=1, cost_mult=2.0)
        assert rows[0]["gross"] - rows[0]["net"] == pytest.approx(_scale() * 0.001)

    def test_a_long_pays_the_policy_rate(self):
        rows = self._flip(tt.Cost(c=0.0, pays_rate=True), rates={(2010, 4): 0.0504})
        assert rows[3]["gross"] - rows[3]["net"] == pytest.approx(_scale() * 0.0002)

    def test_a_short_receives_the_policy_rate(self):
        rows = self._flip(tt.Cost(c=0.0, pays_rate=True),
                          rates={(2010, 4): 0.0504, (2010, 5): 0.0504})
        assert rows[12]["net"] - rows[12]["gross"] == pytest.approx(_scale() * 0.0002)

    def test_an_fx_pair_neither_pays_nor_receives_it(self):
        rows = self._flip(tt.Cost(c=0.0, pays_rate=False), rates={(2010, 4): 0.0504})
        assert rows[3]["net"] == pytest.approx(rows[3]["gross"])


class TestMonthly:
    def test_daily_rows_are_summed_into_their_calendar_month(self):
        jan30, jan31, feb1 = (datetime(2019, m, d, tzinfo=timezone.utc).timestamp()
                              for m, d in ((1, 30), (1, 31), (2, 1)))
        rows = [{"ts": jan30, "net": 0.01}, {"ts": jan31, "net": 0.02}, {"ts": feb1, "net": -0.005}]
        assert tt.monthly(rows) == [((2019, 1), pytest.approx(0.03)), ((2019, 2), -0.005)]


def _months(values, start_year=2005):
    return [((start_year + i // 12, i % 12 + 1), v) for i, v in enumerate(values)]


GOOD = _months([0.02, -0.01, 0.015, 0.0] * 60)          # 20 years, steady
WEAK = _months([0.001, -0.004, 0.004, 0.001] * 60)      # positive but small


class TestVerdict:
    def _checks(self, **over):
        args = dict(net=GOOD, stress=GOOD, ex_gold=GOOD, ex_best=GOOD, gold_only=WEAK)
        args.update(over)
        return tt.verdict(**args)

    def _failed(self, v):
        return sorted(k for k, ok in v["checks"].items() if not ok)

    def test_a_steady_profitable_series_is_confirmed(self):
        v = self._checks()
        assert v["confirmed"] is True
        assert self._failed(v) == []

    def test_fails_when_t_is_under_the_bonferroni_bar(self):
        noisy = _months([0.21, -0.2] * 120)
        v = self._checks(net=noisy, gold_only=_months([-0.01, -0.02] * 120))
        assert v["confirmed"] is False
        assert self._failed(v) == ["t"]

    def test_fails_when_the_first_half_loses(self):
        # One very bad year sinks the first ten; nineteen of twenty years still gain.
        first = [-0.05] * 12 + [0.002, 0.001] * 54
        v = self._checks(net=_months(first + [0.05, 0.03] * 60))
        assert self._failed(v) == ["halves"]

    def test_fails_when_doubled_costs_take_the_profit(self):
        v = self._checks(stress=_months([-0.001] * 240))
        assert self._failed(v) == ["stress"]

    def test_fails_when_half_the_years_or_fewer_are_positive(self):
        year_up, year_down = [0.03] * 12, [-0.001] * 12
        v = self._checks(net=_months((year_up + year_down) * 10))
        assert self._failed(v) == ["years"]

    def test_fails_when_it_loses_without_gold(self):
        v = self._checks(ex_gold=_months([-0.001] * 240))
        assert self._failed(v) == ["ex_gold"]

    def test_fails_when_it_loses_without_its_best_market(self):
        v = self._checks(ex_best=_months([-0.001] * 240))
        assert self._failed(v) == ["ex_best"]

    def test_fails_when_gold_alone_has_the_higher_sharpe(self):
        v = self._checks(gold_only=_months([0.03, 0.029] * 120))
        assert self._failed(v) == ["beats_gold"]

    def test_gold_alone_is_judged_on_the_first_four_conditions_only(self):
        v = tt.verdict(net=GOOD, stress=GOOD)
        assert sorted(v["checks"]) == ["halves", "stress", "t", "years"]
        assert v["confirmed"] is True

    def test_the_bar_is_bonferroni_for_three_trials(self):
        assert tt.T_BAR == pytest.approx(2.128, abs=0.001)


def _trending_markets(n_markets=6, days=2300):
    """Markets that drift one way for two years, then the other, under daily noise."""
    import random
    rng = random.Random(31)
    out = {}
    for i in range(n_markets):
        rets = [(0.0015 if ((d + 80 * i) // 500) % 2 == 0 else -0.0015) + rng.gauss(0, 0.01)
                for d in range(days)]
        out["XAUUSD" if i == 0 else f"M{i}"] = _series(rets)
    return out


class _AlwaysFlip:
    def choice(self, options):
        return -1


class TestControls:
    def test_the_verdict_says_yes_to_markets_with_a_planted_trend(self):
        series = _trending_markets()
        costs = {n: tt.Cost(c=0.0002) for n in series}
        v = tt.judge(series, (21, 63, 252), costs)
        assert v["confirmed"] is True

    def test_the_verdict_says_no_when_every_signal_is_reversed(self):
        series = _trending_markets()
        costs = {n: tt.Cost(c=0.0002) for n in series}
        v = tt.judge(series, (21, 63, 252), costs,
                     flip=lambda path: tt.scramble(path, _AlwaysFlip()))
        assert v["confirmed"] is False
        assert v["mean"] < 0

    def test_the_stress_run_charges_double_and_can_sink_a_thin_profit(self):
        # Steady rise, held long throughout. The markup takes three quarters of
        # the drift: profitable as measured, a loss once the cost is doubled.
        drift = 0.001
        rets = [drift + w for w in _wiggle(800)]
        series = {"XAUUSD": _series(rets)}
        costs = {"XAUUSD": tt.Cost(c=0.0, m=0.75 * drift * 252)}
        v = tt.judge(series, (252,), costs, min_active=1)
        assert v["mean"] > 0
        assert v["checks"]["stress"] is False

    def test_scrambling_redraws_the_sign_only_where_the_signal_changed(self):
        import random
        path = [None, None, 1.0, 1.0, 1.0, -1 / 3, -1 / 3, 1.0, 1.0]
        out = tt.scramble(path, random.Random(4))
        assert out[:2] == [None, None]
        assert [abs(x) for x in out[2:]] == [abs(x) for x in path[2:]]
        assert out[2] == out[3] == out[4] and out[5] == out[6] and out[7] == out[8]

    def test_scrambling_can_reverse_a_signal(self):
        assert tt.scramble([None, 1.0, 1.0, -1.0], _AlwaysFlip()) == [None, -1.0, -1.0, 1.0]


class TestLoader:
    def _write(self, root, symbol, year, records):
        p = tt.year_path(root, symbol, year)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(_blob(records))

    def test_cached_years_are_read_oldest_first(self, tmp_path):
        self._write(tmp_path, "XAUUSD", 2025, [(86400, 2000000, 2010000, 1990000, 2020000, 9.0)])
        self._write(tmp_path, "XAUUSD", 2024, [(86400, 1900000, 1910000, 1890000, 1920000, 9.0)])
        got = runner.load_series(tmp_path, "XAUUSD", 1000.0)
        assert [c for _, c in got] == [1910.0, 2010.0]

    def test_2026_is_never_read(self, tmp_path):
        self._write(tmp_path, "XAUUSD", 2025, [(86400, 2000000, 2010000, 1990000, 2020000, 9.0)])
        bad = tt.year_path(tmp_path, "XAUUSD", 2026)
        bad.write_bytes(b"not a candle file")
        got = runner.load_series(tmp_path, "XAUUSD", 1000.0)
        assert [c for _, c in got] == [2010.0]

    def test_the_download_list_stops_at_2025(self):
        assert max(runner.YEARS) == 2025
