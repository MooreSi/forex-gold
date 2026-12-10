"""Two switches on the Reversal Engine's live path (owner, 2026-12-10).

* ``re_ml_live_gate`` (default 1). The ML gate refuses a live trade whose
  predicted R is below zero. Its AUC is 0.48-0.49, and the trades it lets
  through average -0.061R against -0.047R with no filter, so the owner took it
  out of the live path. 0 stops it refusing anything; the model still scores
  every signal and the shadow log still records what it would have done.
* ``re_daily_stop_r`` (default 0 = off). Once today's closed Reversal Engine
  trades sum to this many R lost, no new live trade is opened until the
  trading day ends. 98 trades were opened after the day was already at -4R or
  worse. Counted in R so it means the same thing at any lot size. Virtual
  tracking continues, so the record and the ML keep learning.

Both fail to the shipped behaviour when they cannot be read. A stop that halts
on a database hiccup turns a measurement fault into a trading halt.
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger("reversal_engine")

_SHIPPED = {"re_ml_live_gate": 1, "re_daily_stop_r": 0.0}


def _param(key: str):
    try:
        from backend.src.services.risk import expert_params
        return expert_params.get(key)
    except Exception as e:                        # noqa: BLE001
        log.debug("[RE-Engine] %s unreadable, using shipped value: %s", key, e)
        return _SHIPPED[key]


def ml_gate_enabled() -> bool:
    return bool(_param("re_ml_live_gate"))


def ml_gate_blocks(predicted_r, threshold: float) -> bool:
    """The ML gate's refusal. No prediction never refuses (fails open, as it
    always has; see ml_handover)."""
    if predicted_r is None or not ml_gate_enabled():
        return False
    return float(predicted_r) < threshold


def daily_stop_r() -> float:
    return float(_param("re_daily_stop_r"))


def _day_start() -> float:
    from backend.src.services.risk import governor
    return governor.calendar_day_start_ts()


def daily_r_stop_reason() -> Optional[str]:
    """Why no new live trade may open today, or None."""
    limit = daily_stop_r()
    if limit <= 0:
        return None
    try:
        from backend.src.services.reversal_engine import daily_r_repo
        today = daily_r_repo.realised_r_since(_day_start())
    except Exception as e:                        # noqa: BLE001
        log.debug("[RE-Engine] daily R stop could not read the day: %s", e)
        return None
    if today > -limit:
        return None
    return (f"daily stop in R: Reversal Engine trades closed today total "
            f"{today:.2f}R, at or past -{limit:.2f}R")
