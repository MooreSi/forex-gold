"""The Reversal Engine's per-cycle reads of `re_signals` must use an index.

2026-12-10, admin console diagnostics from two Windows VPSes on v0.616: the
event loop stalled up to 4.7 s inside `get_all_signals` (`_level_on_cooldown`)
and 3.8 s inside `get_open_signals` (`_already_open`), with `count_today_signals`
and `today_lead_stats` (`_check_correlation`) close behind. All four run on the
event loop every 60 s cycle, and `re_signals` had no index but the one on
`signal_ref`, so each read the whole table and sorted it. The owner's own
table is 7,626 rows in a 75 MB file, the rows wide with JSON columns.

Only the query PLAN is pinned here; what the queries return is pinned
elsewhere and is unchanged.
"""
from __future__ import annotations

import time

FULL_SCAN = "SCAN re_signals"


def _plan(repo, sql: str, *args) -> str:
    rows = repo.get_db().all("EXPLAIN QUERY PLAN " + sql, *args)
    return " | ".join(str(r[-1]) for r in rows)


def _scans(plan: str) -> bool:
    """True for a full table scan. A covering-index scan reads `SCAN re_signals
    USING ...`, which is not one."""
    return any(part.strip() == FULL_SCAN or part.strip().startswith(FULL_SCAN + " ")
               and "USING" not in part
               for part in plan.split("|"))


def test_the_scan_detector_can_see_a_full_scan(fresh_re_db):
    """Negative control: on a column with no index the detector must fire."""
    plan = _plan(fresh_re_db, "SELECT * FROM re_signals WHERE direction = ?", "BUY")
    assert _scans(plan), plan


def test_recent_signals_read_by_index(fresh_re_db):
    plan = _plan(fresh_re_db,
                 "SELECT * FROM re_signals ORDER BY created_at DESC, id DESC LIMIT ?", 20)
    assert not _scans(plan), plan
    assert "TEMP B-TREE" not in plan, plan


def test_open_signals_read_by_index(fresh_re_db):
    plan = _plan(fresh_re_db,
                 "SELECT * FROM re_signals WHERE status IN ('pending','triggered') "
                 "ORDER BY created_at DESC")
    assert not _scans(plan), plan


def test_todays_signals_read_by_index(fresh_re_db):
    day_start = time.time() - 3600
    for sql in (
        "SELECT COUNT(*) FROM re_signals WHERE created_at >= ?",
        "SELECT COUNT(*) FROM re_signals WHERE created_at >= ? AND correlation_confirmed=1",
    ):
        plan = _plan(fresh_re_db, sql, day_start)
        assert not _scans(plan), (sql, plan)


def test_the_repo_functions_issue_the_queries_pinned_above(fresh_re_db):
    """Wiring: the plans above are only worth pinning if these are the
    queries the cycle actually runs."""
    seen: list[str] = []
    db = fresh_re_db.get_db()
    real_all, real_get = db.all, db.get

    def spy_all(sql, *a, **k):
        seen.append(" ".join(sql.split()))
        return real_all(sql, *a, **k)

    def spy_get(sql, *a, **k):
        seen.append(" ".join(sql.split()))
        return real_get(sql, *a, **k)

    db.all, db.get = spy_all, spy_get
    try:
        fresh_re_db.get_all_signals(limit=20)
        fresh_re_db.get_open_signals()
        fresh_re_db.count_today_signals()
        fresh_re_db.count_today_correlated()
    finally:
        db.all, db.get = real_all, real_get

    assert seen[0] == "SELECT * FROM re_signals ORDER BY created_at DESC, id DESC LIMIT ?"
    assert seen[1] == ("SELECT * FROM re_signals WHERE status IN ('pending','triggered') "
                       "ORDER BY created_at DESC")
    assert seen[2] == "SELECT COUNT(*) FROM re_signals WHERE created_at >= ?"
    assert seen[3] == ("SELECT COUNT(*) FROM re_signals WHERE created_at >= ? "
                       "AND correlation_confirmed=1")
