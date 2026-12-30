"""Adaptive risk (docs/todo/032) for the card on Trading > Risk.

Observe only: what each source and strategy would be sized at on its own
record, and what that rule would have been worth. GET only. It changes no lot
size, and with the switch off it reads nothing.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from backend.src.api.deps import engine as engine_dep
from backend.src.controllers import adaptive_risk_controller as adaptive_ctl

router = APIRouter(prefix="/api/risk/adaptive", tags=["risk"])

# A year: the rule reads each book's newest 100 closed trades, and a quiet
# book takes months to make them.
DAYS = Query(365, ge=1, le=3650)


@router.get("")
async def report(days: int = DAYS, eng: Any = Depends(engine_dep)) -> dict:
    return await adaptive_ctl.report(eng, days)
