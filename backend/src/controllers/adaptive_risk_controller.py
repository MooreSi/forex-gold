"""Trading > Risk: the adaptive-risk report (docs/todo/032). Read-only: it
shows what the rule would do and changes no lot size."""
from __future__ import annotations

from backend.src.services.analytics import evidence_risk_report as _report

__all__ = ["report"]


async def report(engine, days: int):
    """Each book's standing multiplier and the rule's scoreboard."""
    return await _report.for_window(engine, days)
