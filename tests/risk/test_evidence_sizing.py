"""Adaptive risk, acting (docs/todo/032 phase 2, owner sign-off 2026-12-31).

`adaptive_risk_act_enabled` makes the rule in `evidence_risk` size trades: a
new automated trade's lot is multiplied by its book's standing (x1.00, x0.50
or x0.25) just before the order is built. What is pinned here:

  * switch OFF (the default): the lot comes back untouched and nothing is
    read, not the trade table and not the broker;
  * it only ever cuts. Never more than it was given, never under 0.01;
  * a lot a person typed is never cut;
  * a template that stages its own fixed lots in the EA is left alone,
    because the EA would ignore the cut and the row would then lie about it;
  * when the trade history cannot be read the lot is left as it was sized,
    which is the size every trade had before this existed;
  * the book is named exactly as the trade table names it, or the standing
    would be looked up under a name no closed trade has.

Fakes and a temp database. Nothing here places, closes or modifies an order,
real or demo.
"""
from __future__ import annotations

import asyncio
import pathlib
import time
from types import SimpleNamespace

import pytest

from backend.src.db import database as db
from backend.src.services.analytics import ticket_maps
from backend.src.services.analytics.labels import strategy_display_label
from backend.src.services.cluster.sync import synced_settings
from backend.src.services.risk import evidence_sizing as es
from backend.src.services.signals import resolution as sr
from tests._fakes import _ReconciliationBridge

REPO = pathlib.Path(__file__).resolve().parents[2]
KEY = "adaptive_risk_act_enabled"
ON = {KEY: 1}
CHANNEL = "TestChannel"
BOOK = (CHANNEL, "Scale Out")

LOSING = [-1.0, -0.9] * 15
WINNING = [1.0, 0.9] * 15


def _rows(book, results):
    return [{"source": book[0], "strategy": book[1], "open_ts": 1000.0 + i * 10,
             "close_ts": 1005.0 + i * 10, "rr": r} for i, r in enumerate(results)]


class _History:
    """Stands in for the trade table: canned rows, and a count of reads."""

    def __init__(self, rows=(), error=None, delay=0.0):
        self.rows, self.error, self.delay, self.reads = list(rows), error, delay, 0

    async def __call__(self, bridge):
        self.reads += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise RuntimeError(self.error)
        return self.rows


@pytest.fixture(autouse=True)
def _fresh_cache():
    es.reset_cache()
    yield
    es.reset_cache()


def _use(monkeypatch, history):
    monkeypatch.setattr(es, "_closed_rows", history)
    return history


def _scale(lot, rs, source=CHANNEL, strategy="scale_out", template=None, bridge=object()):
    return asyncio.run(es.scale_lot(lot, rs, bridge=bridge, source=source,
                                    strategy=strategy, template=template))


# ── the arithmetic ──────────────────────────────────────────────────────────

class TestCut:
    @pytest.mark.parametrize("lot, mult, want", [
        (0.10, 1.00, 0.10),
        (0.10, 0.50, 0.05),
        (0.10, 0.25, 0.02),     # 0.025 rounds DOWN: the cut is never softened
        (0.07, 0.50, 0.03),
        (0.50, 0.25, 0.12),
        (0.03, 0.50, 0.01),     # 0.015 -> 0.01
        (0.01, 0.25, 0.01),     # already the broker's minimum: nothing to cut
    ])
    def test_the_lot_is_cut_and_rounded_down_to_the_broker_step(self, lot, mult, want):
        assert es.cut(lot, mult) == want

    def test_it_never_returns_more_than_it_was_given_or_less_than_the_minimum(self):
        for cents in range(1, 121):
            lot = cents / 100
            for mult in (0.25, 0.5, 1.0):
                got = es.cut(lot, mult)
                assert 0.01 <= got <= lot, (lot, mult, got)

    def test_a_multiplier_above_one_cannot_size_up(self):
        assert es.cut(0.10, 1.5) == 0.10


# ── off ─────────────────────────────────────────────────────────────────────

class TestOffIsUntouched:
    def test_the_lot_comes_back_as_it_went_in(self, monkeypatch):
        _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.13, {}) == 0.13
        assert _scale(0.13, {KEY: 0}) == 0.13

    def test_nothing_is_read(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        _scale(0.13, {KEY: 0})
        assert history.reads == 0

    def test_the_observe_switch_alone_sizes_nothing(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.13, {"adaptive_risk_observe_enabled": 1}) == 0.13
        assert history.reads == 0


# ── on ──────────────────────────────────────────────────────────────────────

class TestOnCutsByTheBooksStanding:
    def test_a_failing_book_trades_a_quarter(self, monkeypatch):
        _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.10, ON) == 0.02

    def test_a_proven_book_keeps_its_size(self, monkeypatch):
        # The control for the test above: same wiring, a winning record.
        _use(monkeypatch, _History(_rows(BOOK, WINNING)))
        assert _scale(0.10, ON) == 0.10

    def test_a_book_with_too_few_trades_trades_half(self, monkeypatch):
        _use(monkeypatch, _History(_rows(BOOK, WINNING[:10])))
        assert _scale(0.10, ON) == 0.05

    def test_a_book_with_no_closed_trade_at_all_trades_half(self, monkeypatch):
        _use(monkeypatch, _History([]))
        assert _scale(0.10, ON) == 0.05

    def test_one_books_record_does_not_size_another(self, monkeypatch):
        _use(monkeypatch, _History(_rows(("Other Channel", "Scale Out"), LOSING)))
        assert _scale(0.10, ON) == 0.05

    def test_the_strategy_is_part_of_the_book(self, monkeypatch):
        _use(monkeypatch, _History(_rows((CHANNEL, "Template: Asian"), LOSING)))
        assert _scale(0.10, ON, strategy="template:Asian") == 0.02
        es.reset_cache()
        assert _scale(0.10, ON, strategy="scale_out") == 0.05

    def test_a_lot_already_too_small_to_place_is_not_touched(self, monkeypatch):
        # Refusing it is the caller's job (lot_sizing.refuse_unplaceable); this
        # must not lift a 0 to 0.01 and place a trade that was sized to nothing.
        _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.0, ON) == 0.0
        assert _scale(0.004, ON) == 0.004


class TestWhatIsLeftAlone:
    OWN_LOTS = {"name": "T", "mode": "grid", "anchors": 1, "pendings": 2,
                "lot_anchor": 0.10, "lot_pending": 0.05, "risk_pct": 0}

    def test_a_template_that_stages_its_own_lots_in_the_ea(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.10, dict(ON, global_sizing_override=0), template=self.OWN_LOTS) == 0.10
        assert history.reads == 0

    def test_the_same_template_is_cut_when_the_app_sends_the_lot(self, monkeypatch):
        # Control: with the override on the EA is sent the computed lot.
        _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.10, dict(ON, global_sizing_override=1), template=self.OWN_LOTS) == 0.02

    def test_a_template_sized_by_its_own_risk_percent_is_cut(self, monkeypatch):
        _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        by_risk = dict(self.OWN_LOTS, risk_pct=1.0)
        assert _scale(0.10, dict(ON, global_sizing_override=0), template=by_risk) == 0.02


# ── when the history cannot be read ─────────────────────────────────────────

class TestItFailsToTheSizeItWasGiven:
    def test_a_history_that_raises(self, monkeypatch):
        _use(monkeypatch, _History(error="bridge down"))
        assert _scale(0.10, ON) == 0.10

    def test_a_history_that_does_not_answer_in_time(self, monkeypatch):
        monkeypatch.setattr(es, "FETCH_TIMEOUT_S", 0.02)
        _use(monkeypatch, _History(_rows(BOOK, LOSING), delay=0.5))
        started = time.monotonic()
        assert _scale(0.10, ON) == 0.10
        assert time.monotonic() - started < 0.4      # the order is not held up

    def test_no_bridge_and_nothing_remembered(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.10, ON, bridge=None) == 0.10
        assert history.reads == 0

    def test_the_last_good_reading_is_kept_when_a_refresh_fails(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        assert _scale(0.10, ON) == 0.02
        monkeypatch.setattr(es, "TTL_S", 0.0)        # every call is now stale
        history.error = "bridge down"
        assert _scale(0.10, ON) == 0.02
        assert history.reads == 2


class TestTheReadingIsRemembered:
    def test_two_orders_close_together_read_the_history_once(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        _scale(0.10, ON)
        _scale(0.10, ON)
        assert history.reads == 1

    def test_it_is_read_again_once_it_is_old(self, monkeypatch):
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        _scale(0.10, ON)
        monkeypatch.setattr(es, "TTL_S", 0.0)
        _scale(0.10, ON)
        assert history.reads == 2

    def test_switching_account_drops_it(self, monkeypatch):
        # Demo and live have different trade tables; the 2026 cache incidents
        # are why every cache registers with the database's invalidators.
        history = _use(monkeypatch, _History(_rows(BOOK, LOSING)))
        _scale(0.10, ON)
        db._invalidate_registered_caches()
        _scale(0.10, ON)
        assert history.reads == 2


# ── the book is the trade table's book ──────────────────────────────────────

class TestTheBookIsNamedAsTheTradeTableNamesIt:
    @pytest.mark.parametrize("tg_source", [
        "Gold Diggers VIP", "Telegram Auto (Gold Diggers VIP)", "Reversal Engine",
        "ORB/IVB Report (auto)", "instant:Gold Diggers VIP", "manual_market", "", None,
    ])
    def test_the_source(self, tg_source):
        assert es.book_for(tg_source, "scale_out")[0] == ticket_maps._label_for(tg_source or "")

    @pytest.mark.parametrize("strategy", ["scale_out", "template:GD VIP - Single", "", "nonsense"])
    def test_the_strategy(self, strategy):
        assert es.book_for("x", strategy)[1] == strategy_display_label(strategy)

    def test_an_example_in_full(self):
        assert es.book_for("Gold Diggers VIP", "template:GD VIP - Single") == (
            "Gold Diggers VIP", "Template: GD VIP - Single")


def test_the_real_trade_table_with_no_closed_trades_reads_as_unproven(fresh_db):
    bridge = _ReconciliationBridge(deal_history=[])
    assert _scale(0.10, ON, bridge=bridge) == 0.05


# ── the switch ──────────────────────────────────────────────────────────────

def test_the_switch_is_a_column_that_defaults_to_off(fresh_db):
    assert db.get_risk_settings()[KEY] == 0


def test_the_module_names_the_same_column():
    assert es.SETTING == KEY


def test_it_follows_the_paired_node():
    # The VPS is the node that trades. A switch that stayed on the Mac would
    # show on and size nothing.
    assert KEY in synced_settings.SYNCED_SETTINGS_KEYS


def test_only_the_sizing_step_the_report_and_the_sync_read_the_switch():
    readers = []
    for path in (REPO / "backend" / "src").rglob("*.py"):
        if KEY in path.read_text(encoding="utf-8"):
            readers.append(path.relative_to(REPO).as_posix())
    assert sorted(readers) == [
        "backend/src/services/analytics/evidence_risk_report.py",
        "backend/src/services/cluster/sync/synced_settings.py",
        "backend/src/services/risk/evidence_sizing.py",
    ]


def test_exactly_three_order_paths_call_the_sizing_step():
    # Signals, resting limit orders, and the Reversal Engine's template limit
    # route, which re-sizes after resolution. Instant market entry is NOT
    # wired (docs/todo/032): a fourth caller appearing here is a sizing change
    # that needs its own sign-off, and one disappearing is a path that went
    # back to full size without anyone deciding it.
    callers = []
    for path in (REPO / "backend" / "src").rglob("*.py"):
        if "evidence_sizing.scale_lot(" in path.read_text(encoding="utf-8"):
            callers.append(path.relative_to(REPO).as_posix())
    assert sorted(callers) == [
        "backend/src/services/reversal_engine/reversal_engine_live_execute.py",
        "backend/src/services/signals/resolution.py",
        "backend/src/services/trading/limit_order_signal.py",
    ]


# ── through the real resolution path ────────────────────────────────────────

def _bridge():
    # 1% of 10,000 over a 10-point stop is 0.10 lots: far enough above the
    # 0.01 floor that a quarter shows.
    return _ReconciliationBridge(
        account={"balance": 10000.0},
        tick=SimpleNamespace(bid=2399.8, ask=2400.2, spread_points=4.0))


def _insert(source=CHANNEL):
    with db.db() as conn:
        conn.execute(
            "INSERT INTO vantage_signals (signal_id, source_name, direction, entry_low, "
            "entry_high, stop_loss, tp1, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("sig-1", source, "BUY", 2399.0, 2401.0, 2390.0, 2420.0, "pending", time.time()))


def _resolve(**kwargs):
    return asyncio.run(sr.resolve_open_trade_params(_bridge(), "sig-1", **kwargs))


def _baseline():
    db.update_risk_settings({"risk_per_trade_pct": 1.0, "max_lot_size": 1.0})
    _insert()
    resolved = _resolve()
    assert resolved["lot_size"] >= 0.08, resolved["lot_size"]   # a quarter must show
    return resolved["lot_size"], es.book_for(CHANNEL, resolved["strategy"])


class TestResolution:
    def test_off_the_lot_is_unchanged_whatever_the_record(self, fresh_db, monkeypatch):
        base, book = _baseline()
        history = _use(monkeypatch, _History(_rows(book, LOSING)))
        assert _resolve()["lot_size"] == base
        assert history.reads == 0

    def test_on_a_failing_book_is_resolved_at_a_quarter(self, fresh_db, monkeypatch):
        base, book = _baseline()
        _use(monkeypatch, _History(_rows(book, LOSING)))
        db.update_risk_settings({KEY: 1})
        assert _resolve()["lot_size"] == es.cut(base, 0.25)
        assert _resolve()["lot_size"] < base

    def test_on_a_proven_book_is_resolved_at_full_size(self, fresh_db, monkeypatch):
        base, book = _baseline()
        _use(monkeypatch, _History(_rows(book, WINNING)))
        db.update_risk_settings({KEY: 1})
        assert _resolve()["lot_size"] == base

    def test_on_a_lot_a_person_typed_is_not_cut(self, fresh_db, monkeypatch):
        _, book = _baseline()
        history = _use(monkeypatch, _History(_rows(book, LOSING)))
        db.update_risk_settings({KEY: 1})
        assert _resolve(lot_size_override=0.09)["lot_size"] == 0.09
        assert history.reads == 0
