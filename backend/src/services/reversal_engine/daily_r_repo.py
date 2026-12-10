"""Read-only core-DB sum behind the Reversal Engine's daily stop in R.

`live_gates` holds the rule; this holds the SQL. Opens the core database
through a `mode=ro` URI, as `executed_label_repo` does. Nothing here writes.
"""
from __future__ import annotations

import sqlite3

SOURCE = "Reversal Engine"


def realised_r_since(since_ts: float) -> float:
    """Sum of net P&L over initial risk for Reversal Engine trades closed at or
    after `since_ts`. A trade with no recorded risk is left out: it cannot be
    stated in R."""
    from backend.src.db import database as _mdb
    conn = sqlite3.connect(f"file:{_mdb._DB_PATH}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(net_pnl / initial_risk), 0.0) "
            "FROM vantage_simulated_trades "
            "WHERE tg_source=? AND status='closed' AND close_time >= ? "
            "AND initial_risk > 0 AND net_pnl IS NOT NULL",
            (SOURCE, float(since_ts))).fetchone()
    finally:
        conn.close()
    return float(row[0] or 0.0)
