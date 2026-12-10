"""Entry guards for the Reversal Engine: four ways a signal is born or kept
when the setup it describes is already the break, not the bounce.

From the 2026-12-10 review (821 real trades, the virtual benchmark, and the
code). Each guard is an Expert Tunable, and **every default reproduces the
behaviour that shipped before it**, so installing this changes nothing about
what the engine trades until the owner moves a dial (golden rule 3):

* ``re_round_bias_bypass`` (default 1). A level may be faded against the H1
  bias when its score is 0.75 or more. Round levels score 0.88-0.95 at the
  distances the engine trades them, so for round_5 and round_10 the bias
  filter never applied -- the worst level types in the benchmark. 0 refuses a
  round level against the bias whatever its score.
* ``re_stack_guard_pts`` (default 3.0). A new signal is refused when an open
  signal in the same direction sits within this many points. At 3.0 a round
  level 5 points away passes, so a trend can stack BUYs down successive round
  levels. 5.5 covers one round step.
* ``re_skip_born_in_zone`` (default 0). Creation needs price only 1 point from
  the level, but the zone reaches 2 (3 when ATR is high), so a signal can be
  born already inside its zone and fill on the next 5-second poll. 1 refuses
  those.
* ``re_cancel_broken_pending`` (default 0). A pending signal is cancelled only
  by its 2-hour expiry, so a BUY whose level broke while it waited still fills
  when price retests the zone from below. 1 expires a pending signal once price
  is beyond the far side of its zone. Never applied to a signal whose broker
  legs were already staged at creation: cancelling the row would leave those
  orders resting with nothing tracking them.

The accessors fail to the shipped behaviour if the catalogue cannot be read.
A guard that refuses on a missing setting would halt the engine on a database
hiccup, which is a worse fault than the one it exists to fix.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

log = logging.getLogger("reversal_engine")

ROUND_TYPES = frozenset({"round_5", "round_10"})

# The score at or above which a level may be faded against the H1 bias.
# Unchanged from the inline rule in reversal_engine_service.
COUNTER_BIAS_MIN_SCORE = 0.75

# What each tunable defaulted to before it existed. Read on failure.
_SHIPPED = {
    "re_round_bias_bypass": 1,
    "re_stack_guard_pts": 3.0,
    "re_skip_born_in_zone": 0,
    "re_cancel_broken_pending": 0,
}


def _param(key: str):
    try:
        from backend.src.services.risk import expert_params
        return expert_params.get(key)
    except Exception as e:                        # noqa: BLE001
        log.debug("[RE-Engine] %s unreadable, using shipped value: %s", key, e)
        return _SHIPPED[key]


def round_bias_bypass_allowed() -> bool:
    return bool(_param("re_round_bias_bypass"))


def stack_guard_pts() -> float:
    return float(_param("re_stack_guard_pts"))


def skip_born_in_zone() -> bool:
    return bool(_param("re_skip_born_in_zone"))


def cancel_broken_pending() -> bool:
    return bool(_param("re_cancel_broken_pending"))


def against_bias(htf_bias: str, direction: str) -> bool:
    bias = str(htf_bias or "").lower()
    side = str(direction or "").upper()
    return (bias == "bullish" and side == "SELL") or (bias == "bearish" and side == "BUY")


def bias_blocks(htf_bias: str, direction: str, level: dict,
                allow_round_bypass: Optional[bool] = None) -> bool:
    """True when the H1 bias refuses this level.

    With the bypass allowed this is exactly the old inline rule: against the
    bias, refused below a score of 0.75."""
    if not against_bias(htf_bias, direction):
        return False
    if float(level.get("score") or 0.0) < COUNTER_BIAS_MIN_SCORE:
        return True
    allow = round_bias_bypass_allowed() if allow_round_bypass is None else allow_round_bypass
    return (not allow) and level.get("type") in ROUND_TYPES


def stacked(direction: str, level_price: float, open_signals: Iterable[dict],
            within_pts: float, exclude_ref: str = "") -> bool:
    """An open signal in the same direction within `within_pts` of this level."""
    for s in open_signals:
        if exclude_ref and s.get("signal_ref") == exclude_ref:
            continue
        if (s.get("direction") == direction
                and abs(float(s.get("level_price", 0) or 0) - level_price) <= within_pts):
            return True
    return False


def born_in_zone(sig: dict, price: float) -> bool:
    """Price already inside the signal's entry zone. False if the zone is
    missing: an unreadable zone is not evidence of anything."""
    try:
        lo, hi = float(sig["entry_low"]), float(sig["entry_high"])
    except (KeyError, TypeError, ValueError):
        return False
    return lo <= float(price) <= hi


def level_broken(sig: dict, price: float) -> bool:
    """Price beyond the far side of the zone: below a BUY's, above a SELL's."""
    try:
        lo, hi = float(sig["entry_low"]), float(sig["entry_high"])
    except (KeyError, TypeError, ValueError):
        return False
    side = str(sig.get("direction") or "").upper()
    if side == "BUY":
        return float(price) < lo
    if side == "SELL":
        return float(price) > hi
    return False


def staged_at_broker(sig: dict) -> bool:
    return bool(sig.get("vantage_signal_id") or sig.get("mt5_ticket"))


def should_cancel_pending(sig: dict, price: float) -> bool:
    return (cancel_broken_pending() and not staged_at_broker(sig)
            and level_broken(sig, price))


# The configuration the "structural guards" shadow variant measures: the
# three creation-time guards switched on, with one round step for stacking.
SHADOW_STACK_PTS = 5.5


def structural_refusals(sig: dict, open_signals: Iterable[dict]) -> list[str]:
    """Which creation-time guards WOULD have refused this signal, read off the
    signal row at fill time. For the shadow log only; decides nothing."""
    why: list[str] = []
    if (str(sig.get("level_type") or "") in ROUND_TYPES
            and against_bias(sig.get("htf_bias") or "", sig.get("direction") or "")):
        why.append("round level against bias")
    created_at = sig.get("price_at_signal")
    if created_at is not None and born_in_zone(sig, float(created_at)):
        why.append("born inside its zone")
    try:
        level = float(sig.get("level_price") or 0.0)
    except (TypeError, ValueError):
        level = 0.0
    if level > 0 and stacked(str(sig.get("direction") or ""), level, open_signals,
                             SHADOW_STACK_PTS, exclude_ref=str(sig.get("signal_ref") or "")):
        why.append("stacked on an open signal")
    return why
