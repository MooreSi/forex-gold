"""Owner's 2026-12-10 decisions on the Reversal Engine's live path:

* take the ML gate out of the live path (its AUC is 0.48-0.49 and the trades
  it lets through average -0.061R against -0.047R with no filter);
* a daily stop counted in R (98 trades opened after the day was already at
  -4R or worse);
* retrain the ML on the geometry the engine actually trades.

Each is an Expert Tunable whose DEFAULT is the shipped behaviour; the owner's
values are applied as settings, not baked into the code.

Nothing here reaches a broker. Trades are rows in a temporary database.
"""
from __future__ import annotations

import inspect
import json
import sqlite3
import time

import pytest

from backend.src.services.reversal_engine import live_gates as lg
from backend.src.services.reversal_engine import reversal_engine_live_execute as ex
from backend.src.services.reversal_engine import shadow
from backend.src.services.risk import expert_params as ep


# ── the ML gate ──────────────────────────────────────────────────────────

class TestMlGate:
    def test_on_by_default_and_blocks_a_negative_prediction(self, fresh_db):
        assert lg.ml_gate_enabled() is True
        assert lg.ml_gate_blocks(-0.1, 0.0) is True
        assert lg.ml_gate_blocks(0.1, 0.0) is False

    def test_no_prediction_never_blocks(self, fresh_db):
        assert lg.ml_gate_blocks(None, 0.0) is False

    def test_switched_off_nothing_is_blocked(self, fresh_db):
        ep.set_params({"re_ml_live_gate": 0})
        assert lg.ml_gate_blocks(-5.0, 0.0) is False

    def test_the_live_path_asks_the_switch(self):
        src = inspect.getsource(ex)
        assert "live_gates.ml_gate_blocks(fresh_prob, _ML_BLOCK_THRESHOLD)" in src
        assert "float(fresh_prob) < _ML_BLOCK_THRESHOLD:" not in src

    def test_the_champion_follows_the_live_gate(self):
        """With the gate off, the shadow's "live (champion)" must not keep
        refusing on the ML floor, or it stops describing live."""
        champ = next(v for v in shadow.DEFAULT_VARIANTS if v.is_champion)
        ctx = {"ml_prob": -0.5}
        assert shadow.decide(champ, {**ctx, "ml_gate_on": True})[0] is False
        assert shadow.decide(champ, {**ctx, "ml_gate_on": False})[0] is True
        floor = next(v for v in shadow.DEFAULT_VARIANTS if v.name == "ML floor 0.50")
        assert shadow.decide(floor, {**ctx, "ml_gate_on": False})[0] is False

    def test_the_live_path_tells_the_shadow_whether_the_gate_is_on(self):
        assert '"ml_gate_on": live_gates.ml_gate_enabled()' in inspect.getsource(ex)


# ── the daily stop in R ──────────────────────────────────────────────────

@pytest.fixture
def trades_db(tmp_path, monkeypatch):
    path = tmp_path / "core.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE vantage_simulated_trades (tg_source TEXT, status TEXT,"
              " close_time REAL, net_pnl REAL, initial_risk REAL)")
    c.commit()
    c.close()
    from backend.src.db import database as _mdb
    monkeypatch.setattr(_mdb, "_DB_PATH", str(path))

    def add(rows):
        conn = sqlite3.connect(path)
        conn.executemany("INSERT INTO vantage_simulated_trades VALUES (?,?,?,?,?)", rows)
        conn.commit()
        conn.close()
    return add


NOW = 1_800_000_000.0
DAY = NOW - 6 * 3600


class TestDailyStopInR:
    def test_sums_only_todays_closed_reversal_trades(self, trades_db):
        from backend.src.services.reversal_engine import daily_r_repo
        trades_db([
            ("Reversal Engine", "closed", DAY + 60, -10.0, 10.0),    # -1R
            ("Reversal Engine", "closed", DAY + 120, 15.0, 10.0),    # +1.5R
            ("Reversal Engine", "closed", DAY - 60, -50.0, 10.0),    # yesterday
            ("Reversal Engine", "open", DAY + 60, -50.0, 10.0),      # still open
            ("GD VIP", "closed", DAY + 60, -50.0, 10.0),             # other source
            ("Reversal Engine", "closed", DAY + 60, -50.0, None),    # no risk
        ])
        assert daily_r_repo.realised_r_since(DAY) == pytest.approx(0.5)

    def test_off_by_default(self, fresh_db, trades_db, monkeypatch):
        trades_db([("Reversal Engine", "closed", DAY + 60, -100.0, 10.0)])
        monkeypatch.setattr(lg, "_day_start", lambda: DAY)
        assert lg.daily_r_stop_reason() is None

    def test_stops_once_the_day_reaches_the_limit(self, fresh_db, trades_db, monkeypatch):
        trades_db([("Reversal Engine", "closed", DAY + 60, -10.0, 10.0)] * 3)
        monkeypatch.setattr(lg, "_day_start", lambda: DAY)
        ep.set_params({"re_daily_stop_r": 3.0})
        why = lg.daily_r_stop_reason()
        assert why is not None and "-3.00R" in why

    def test_not_before_the_limit(self, fresh_db, trades_db, monkeypatch):
        trades_db([("Reversal Engine", "closed", DAY + 60, -10.0, 10.0)] * 2)
        monkeypatch.setattr(lg, "_day_start", lambda: DAY)
        ep.set_params({"re_daily_stop_r": 3.0})
        assert lg.daily_r_stop_reason() is None

    def test_an_unreadable_ledger_does_not_halt_trading(self, fresh_db, monkeypatch):
        from backend.src.services.reversal_engine import daily_r_repo

        def boom(_ts):
            raise sqlite3.OperationalError("locked")
        monkeypatch.setattr(daily_r_repo, "realised_r_since", boom)
        ep.set_params({"re_daily_stop_r": 3.0})
        assert lg.daily_r_stop_reason() is None

    def test_the_live_path_checks_it_before_any_order(self):
        src = inspect.getsource(ex._LiveExecuteMixin._try_live_execute)
        stop = src.index("live_gates.daily_r_stop_reason()")
        assert stop < src.index("self._main_eng.create_signal(")
        assert '"skipped:daily_r_stop"' in src


# ── training on the geometry that trades ────────────────────────────────

def _row(i, kind):
    from backend.src.services.reversal_engine.ml_engine._feature_schema import FEATURE_NAMES
    row = {"id": i, "status": "closed", "outcome": "loss", "net_pnl_dollars": -50.0,
           "sl_dist": 5.0, "created_at": time.time(), "trigger_time": time.time(),
           "close_time": time.time(),
           "ml_features_json": json.dumps([0.5] * len(FEATURE_NAMES))}
    if kind == "template":
        row["virtual_exit_json"] = json.dumps({"model": "template"})
        row["virtual_risk_pts"] = 5.0
    return row


class TestTemplateEraTraining:
    def test_the_geometry_test(self):
        from backend.src.services.reversal_engine.ml_engine import _training_data as td
        assert td.on_trading_geometry(_row(1, "template")) is True
        assert td.on_trading_geometry(_row(2, "ladder")) is False
        assert td.on_trading_geometry({**_row(3, "ladder"), "live_exec_status": "executed"}) is True

    def _set(self, monkeypatch):
        from backend.src.services.reversal_engine import reversal_engine_repo as re_db
        from backend.src.services.reversal_engine import vol_regime as _vol
        from backend.src.services.ml_merge import union as _merge
        from backend.src.services.reversal_engine.ml_engine import _training_data as td
        rows = [_row(1, "ladder"), _row(2, "template"), _row(3, "ladder"), _row(4, "template")]
        monkeypatch.setattr(re_db, "get_ml_training_data", lambda: rows)
        monkeypatch.setattr(_vol, "feature_enabled", lambda: False)
        monkeypatch.setattr(_merge, "with_imported", lambda _k, r: r)
        monkeypatch.setattr(td, "_learning_switches", lambda: (False, False))
        return td

    def test_by_default_every_row_trains(self, fresh_db, monkeypatch):
        td = self._set(monkeypatch)
        X, _y, _w = td._get_training_set()
        assert len(X) == 4

    def test_switched_on_only_the_trading_geometry_trains(self, fresh_db, monkeypatch):
        td = self._set(monkeypatch)
        ep.set_params({"re_ml_template_era_only": 1})
        X, _y, _w = td._get_training_set()
        assert len(X) == 2
