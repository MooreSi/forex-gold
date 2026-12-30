"""The Adaptive risk switch (docs/todo/032, migration 67).

`adaptive_risk_observe_enabled` is a column on the risk settings row, off by
default, and it follows the paired node. Off, the report reads nothing. On, it
reads the Analysis table and changes nothing: it is a display switch, and no
order path reads it (pinned here).

Nothing reaches a broker: the trade table is a canned list.
"""
from __future__ import annotations

import asyncio
import pathlib

from backend.src.db import database as db
from backend.src.services.analytics import evidence_risk_report as rep
from backend.src.services.cluster.sync import synced_settings

REPO = pathlib.Path(__file__).resolve().parents[2]
KEY = "adaptive_risk_observe_enabled"


class _Table:
    def __init__(self):
        self.calls = 0

    async def closed_trades(self, engine, days, today=False):
        self.calls += 1
        return {"rows": [], "error": None}


def test_the_switch_is_a_column_that_defaults_to_off(fresh_db):
    assert db.get_risk_settings()[KEY] == 0


def test_the_report_names_the_same_column():
    assert rep.SETTING == KEY


def test_it_follows_the_paired_node():
    assert KEY in synced_settings.SYNCED_SETTINGS_KEYS


def test_off_by_default_the_report_reads_nothing(fresh_db, monkeypatch):
    table = _Table()
    monkeypatch.setattr(rep, "_trade_table", table)
    assert asyncio.run(rep.for_window(object(), 365)) == {"enabled": False}
    assert table.calls == 0


def test_switched_on_through_the_real_settings_row_it_reads_the_table(fresh_db, monkeypatch):
    table = _Table()
    monkeypatch.setattr(rep, "_trade_table", table)
    db.update_risk_settings({KEY: 1})
    out = asyncio.run(rep.for_window(object(), 365))
    assert table.calls == 1
    assert out["enabled"] is True


def test_only_the_report_reads_the_switch():
    # A display switch that something on an order path also read would be a
    # sizing switch nobody signed off.
    readers = []
    for path in (REPO / "backend" / "src").rglob("*.py"):
        if KEY in path.read_text(encoding="utf-8"):
            readers.append(path.relative_to(REPO).as_posix())
    assert sorted(readers) == [
        "backend/src/services/analytics/evidence_risk_report.py",
        "backend/src/services/cluster/sync/synced_settings.py",
    ]
