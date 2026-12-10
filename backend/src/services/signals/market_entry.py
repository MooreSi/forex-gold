"""Fill a market entry ("Entry: Now") from the live price.

A parser has no bridge, so type_layout.parse_type_layout_market_signal
returns the signal with no entry and `entry_at_market: True`. scan_messages
calls this straight after classify_and_parse, before the parsing overrides,
Mirror Copy, the staleness check and the record -- every one of which reads
entry_low/entry_high as numbers.

The entry is the price the trade would actually be opened at: the ask for a
BUY, the bid for a SELL. Both ends of the zone are that one price, so every
later step (validate_signal's side checks on SL and TP, the R:R filter,
Mirror Copy's pivot) sees an ordinary single-price signal.

No live price means no signal: the caller drops the message for this cycle,
and the 4-minute staleness guard stops a later cycle from trading it late.
Nothing here places, closes or modifies an order.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


async def resolve_market_entry(parsed: dict, bridge: Any) -> bool:
    """True if `parsed` is ready to go on (it was priced already, or its
    market entry has been filled in place); False if it is a market entry
    and no live price was available, in which case it must be dropped."""
    if not parsed.pop("entry_at_market", False):
        return True
    tick = await bridge.get_tick() if bridge is not None else None
    if not tick:
        log.warning("[MarketEntry] %s 'Entry: Now' signal dropped — no live price",
                    parsed.get("direction"))
        return False
    price = float(tick.ask if str(parsed.get("direction")).upper() == "BUY" else tick.bid)
    parsed["entry_low"] = parsed["entry_high"] = price
    log.info("[MarketEntry] %s entry set to the live price %.2f", parsed.get("direction"), price)
    return True
