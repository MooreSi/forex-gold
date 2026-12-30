"""Adaptive risk's one endpoint (docs/todo/032): a GET, read-only.

It forwards the window to the controller and returns what comes back. Nothing
here reaches a broker or a database: the controller function is replaced.
"""
from __future__ import annotations

from backend.src.api.routers import adaptive_risk as adaptive_router


def test_it_forwards_the_window_and_returns_the_report(make_client, monkeypatch):
    seen = []

    async def _report(eng, days):
        seen.append(days)
        return {"enabled": True, "books": []}

    monkeypatch.setattr(adaptive_router.adaptive_ctl, "report", _report)
    body = make_client().get("/api/risk/adaptive?days=90").json()
    assert seen == [90]
    assert body == {"enabled": True, "books": []}


def test_the_window_defaults_to_a_year(make_client, monkeypatch):
    # The rule reads each book's newest 100 closed trades, and a quiet book
    # takes months to make them. A 30-day default would judge most books on
    # too little and call them all unproven.
    seen = []

    async def _report(eng, days):
        seen.append(days)
        return {"enabled": False}

    monkeypatch.setattr(adaptive_router.adaptive_ctl, "report", _report)
    make_client().get("/api/risk/adaptive")
    assert seen == [365]


def test_it_has_no_write_routes():
    assert {m for r in adaptive_router.router.routes for m in r.methods} == {"GET"}
