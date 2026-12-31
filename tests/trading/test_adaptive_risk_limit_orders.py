"""Adaptive risk on the resting-order route (docs/todo/032 phase 2).

`handle_limit_order_signal` sizes its own lot and never passes through
`resolve_open_trade_params`, so the cut in resolution does not cover it. This
pins that the lot the EA is SENT for a resting order is the cut one, and that
the book it is looked up under is the one the filled trade will be filed
under: the pending signal's own stored source and strategy.

The harness is the one in tests/core/test_limit_order_template_management.py,
reused rather than copied. The EA is a fake that records its arguments.
Nothing here places, closes or modifies an order, real or demo.
"""
from __future__ import annotations

import pytest

from backend.src.db import database as db
from backend.src.services.risk import evidence_sizing as es
from tests.core.test_limit_order_template_management import CHANNEL, _place, _template

KEY = "adaptive_risk_act_enabled"
RISK_SIZED = 0.07          # what the harness's fake risk sizing returns
LOSING = [-1.0, -0.9] * 15
WINNING = [1.0, 0.9] * 15


def _rs(**over):
    return dict({"risk_per_trade_pct": 0.5, "strategy_lot_size": 0, "max_lot_size": 0.10,
                 "lk_entry_realignment": 0}, **over)


def _history(monkeypatch, book, results):
    rows = [{"source": book[0], "strategy": book[1], "open_ts": 1000.0 + i * 10,
             "close_ts": 1005.0 + i * 10, "rr": r} for i, r in enumerate(results)]

    async def _closed_rows(bridge):
        return rows
    monkeypatch.setattr(es, "_closed_rows", _closed_rows)


@pytest.fixture(autouse=True)
def _fresh_cache():
    es.reset_cache()
    yield
    es.reset_cache()


async def _book_of_the_stored_order(fresh_db):
    """Place one order with the switch off and read back how it was stored."""
    ea = await _place(fresh_db, _template(risk_pct=1.0), rs=_rs())
    assert ea.calls[0]["lot_size"] == RISK_SIZED
    with db.db() as conn:
        source, = conn.execute("SELECT source_name FROM vantage_signals").fetchone()
        strategy, = conn.execute("SELECT strategy FROM vantage_pending_orders").fetchone()
    return es.book_for(source, strategy)


@pytest.mark.asyncio
async def test_off_the_resting_order_is_sent_the_lot_as_sized(fresh_db, monkeypatch):
    book = await _book_of_the_stored_order(fresh_db)
    _history(monkeypatch, book, LOSING)
    ea = await _place(fresh_db, _template(risk_pct=1.0), rs=_rs(**{KEY: 0}))
    assert ea.calls[0]["lot_size"] == RISK_SIZED


@pytest.mark.asyncio
async def test_on_a_failing_book_rests_at_a_quarter(fresh_db, monkeypatch):
    book = await _book_of_the_stored_order(fresh_db)
    assert book[0] == f"Telegram Auto ({CHANNEL})"
    _history(monkeypatch, book, LOSING)
    ea = await _place(fresh_db, _template(risk_pct=1.0), rs=_rs(**{KEY: 1}))
    assert ea.calls[0]["lot_size"] == es.cut(RISK_SIZED, 0.25) == 0.01


@pytest.mark.asyncio
async def test_on_a_proven_book_rests_at_full_size(fresh_db, monkeypatch):
    # The control: the same wiring with a winning record leaves the lot alone.
    book = await _book_of_the_stored_order(fresh_db)
    _history(monkeypatch, book, WINNING)
    ea = await _place(fresh_db, _template(risk_pct=1.0), rs=_rs(**{KEY: 1}))
    assert ea.calls[0]["lot_size"] == RISK_SIZED


@pytest.mark.asyncio
async def test_on_a_book_nobody_has_traded_rests_at_half(fresh_db, monkeypatch):
    _history(monkeypatch, ("Somebody Else", "Scale Out"), LOSING)
    ea = await _place(fresh_db, _template(risk_pct=1.0), rs=_rs(**{KEY: 1}))
    assert ea.calls[0]["lot_size"] == es.cut(RISK_SIZED, 0.5) == 0.03


@pytest.mark.asyncio
async def test_on_a_template_that_sets_its_own_lots_is_left_alone(fresh_db, monkeypatch):
    book = await _book_of_the_stored_order(fresh_db)
    _history(monkeypatch, book, LOSING)
    own_lots = _template(risk_pct=0.0, lot_anchor=0.05)
    ea = await _place(fresh_db, own_lots, rs=_rs(**{KEY: 1, "global_sizing_override": 0}))
    assert ea.calls[0]["lot_size"] == 0.05
