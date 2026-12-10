"""The "Type: / Entry: / TPn: __ price / SL: __ price" signal layout.

Reported by a user on 2026-12-09, whose channel posts:

    #XAUUSD SIGNAL
    Type:  Sell
    Entry:       3777 / 3782
    TP1: __  3770
    TP2: __  3765
    TP3: __. 3760
    TP4: __. 3755
    SL: __   3890

None of parser.py's layouts read it. Format B keys its direction on the word
"Direction", and every TP/SL pattern there wants the number straight after the
colon, so the "__" / "__." filler this channel puts in front of each price
defeated them all. Worse, the message was not signal-shaped by the app's own
test, so it never reached the Unrecognised queue either: it vanished.

Kept in its own module rather than in parser.py, which is close to the
800-line ceiling. Called from scan_parse_classify.classify_and_parse after
Format A/B and GD2 have had their turn, and from the REF backfill's
parse_stored_message, which must mirror the live pipeline.

Deliberately general, so the next channel in this family parses too:
  * the direction label may be Type, Order Type, Side, Action or Direction;
  * the entry may be a range (/, -, en/em dash, "to") or a single price;
  * TPs may be numbered (TP1..TP8) or bare ("TP 3770"), and a TP whose value
    is not a number ("TP4: open") is skipped rather than misread;
  * any run of spaces, underscores, dots, colons, dashes, '=', '>', '@' or
    '*' between a label and its price is filler -- on the same line only.

And deliberately strict where money is concerned: a message naming any
instrument other than XAUUSD is refused outright, and no signal is returned
without a stop loss and at least one take profit. The returned dict then
faces the same validate_signal and pre-trade gates as every other parser's.
"""
from __future__ import annotations

import re
from typing import Optional

from backend.src.services.signals._instrument import names_another_instrument
from backend.src.services.signals._tp_autocorrect import _autocorrect_tps
from backend.src.services.signals.parser import (
    _DIRECTION_B_RE, _DIRECTION_RE as _FORMAT_A_DIRECTION_RE, _GD2_DIRECTION_RE,
    _GD2_LIMITS_DIRECTION_RE, _GD2_ZONE_DIRECTION_RE, _f,
)

# Every other layout's direction trigger -- a follow-up naming any of them is
# a signal of its own, never the second half of a held one.
_OTHER_LAYOUT_DIRECTIONS = (
    _FORMAT_A_DIRECTION_RE, _DIRECTION_B_RE, _GD2_DIRECTION_RE,
    _GD2_ZONE_DIRECTION_RE, _GD2_LIMITS_DIRECTION_RE,
)

# Filler between a label and its price. Same line only: never [\s], which
# would let "TP2:" with no value borrow the number from the line below.
_FILL = r'[ \t\xa0:_.\-–—=>@*]*'
_NUM = r'(\d+(?:[.,]\d+)?)'

_DIRECTION_RE = re.compile(
    r'^[ \t\xa0*_]*(?:Order[ \t\xa0]*)?(?:Type|Side|Action|Direction)'
    r'[ \t\xa0*_]*[:\-=][ \t\xa0*_]*(BUY|SELL)\b',
    re.IGNORECASE | re.MULTILINE,
)
_ENTRY_RE = re.compile(
    r'^[ \t\xa0*_]*Entry(?:[ \t\xa0]*(?:Zone|Price|Area|Point))?' + _FILL + _NUM
    + r'(?:[ \t\xa0]*(?:[/\-–—]|to)[ \t\xa0]*' + _NUM + r')?',
    re.IGNORECASE | re.MULTILINE,
)
# "TP 3770" must read as 3770, never ordinal 3 with a price of 770: the
# ordinal is a single digit not followed by another digit. And when an
# ordinal IS there it must be consumed, not optionally skipped -- otherwise
# "TP2: open" backtracks to read the ordinal 2 as a price of 2.0.
_TP_ORDINAL = r'[ \t\xa0]*\d(?!\d)'
_TP_RE = re.compile(
    r'\bTP(?:' + _TP_ORDINAL + r'|(?!' + _TP_ORDINAL + r'))' + _FILL + _NUM,
    re.IGNORECASE,
)
_SL_RE = re.compile(r'\b(?:SL|S/L|Stop[ \t\xa0]*Loss)\b' + _FILL + _NUM, re.IGNORECASE)

def is_type_layout_signal(text: str) -> bool:
    """True if `text` has this layout's shape: a direction label line AND an
    Entry line with a price. Shape only -- a message that passes here but
    does not parse is what the Unrecognised queue is for."""
    if not text:
        return False
    clean = text.replace("*", "")
    return bool(_DIRECTION_RE.search(clean) and _ENTRY_RE.search(clean))


def _levels(clean: str) -> dict:
    """The stop loss and up to eight take profits the text states, in order
    of appearance. Absent values come back as None."""
    sl_m = _SL_RE.search(clean)
    tps: list[float] = []
    for tm in _TP_RE.finditer(clean):
        v = _f(tm.group(1))
        if v not in tps:
            tps.append(v)
    tps = tps[:8]
    out = {"stop_loss": _f(sl_m.group(1)) if sl_m else None}
    for i in range(1, 9):
        out[f"tp{i}"] = tps[i - 1] if i <= len(tps) else None
    return out


def _direction_and_entry(clean: str) -> tuple[str, float, float]:
    direction = _DIRECTION_RE.search(clean).group(1).upper()
    em = _ENTRY_RE.search(clean)
    a = _f(em.group(1))
    b = _f(em.group(2)) if em.group(2) else a
    return direction, min(a, b), max(a, b)


def parse_type_layout_signal(text: str) -> Optional[dict]:
    """Parse one message in this layout. Returns a parse_gold_signal()-shaped
    dict, or None if it is not a complete XAUUSD signal."""
    if not is_type_layout_signal(text):
        return None
    clean = text.replace("*", "")
    if names_another_instrument(clean):
        return None

    direction, entry_low, entry_high = _direction_and_entry(clean)
    levels = _levels(clean)
    if levels["stop_loss"] is None or levels["tp1"] is None:
        return None

    raw = {
        "direction": direction,
        "entry_low": entry_low,
        "entry_high": entry_high,
        **levels,
    }
    return _autocorrect_tps(direction, entry_low, entry_high, raw)



# ── Split signals ────────────────────────────────────────────────────────────
# A channel may post the direction and entry first and the levels in a second
# message, or add them by editing the first. The partial is what the
# second-message hold and the pending_followup row are made from; the
# follow-up is what completes a hold. See classify_and_parse.


def parse_type_layout_partial(text: str) -> Optional[dict]:
    """Direction + entry with the stop loss or every take profit still to
    come. Returns the parse_partial_any_format() shape -- direction, entry
    and whatever SL/TPs the message DID state (a stated stop must survive a
    bare execution on timeout) -- or None when the message is a complete
    signal, another instrument, or not this layout."""
    if not is_type_layout_signal(text):
        return None
    clean = text.replace("*", "")
    if names_another_instrument(clean):
        return None
    levels = _levels(clean)
    if levels["stop_loss"] is not None and levels["tp1"] is not None:
        return None
    direction, entry_low, entry_high = _direction_and_entry(clean)
    return {"direction": direction, "entry_low": entry_low,
            "entry_high": entry_high, **levels}


def parse_type_layout_followup(text: str) -> Optional[dict]:
    """A levels-only message in this layout's syntax ("TP1: __ 3770",
    "SL: __ 3890"): {"stop_loss", "tp1".."tp8"}, or None.

    Refuses anything naming a direction in ANY layout, or an entry: such a
    message is a signal of its own and must go through the normal parsers,
    never be swallowed as the second half of an older one. Refuses another
    instrument for the same reason the full parser does."""
    if not text:
        return None
    clean = text.replace("*", "")
    if _DIRECTION_RE.search(clean) or _ENTRY_RE.search(clean):
        return None
    if any(rx.search(clean) for rx in _OTHER_LAYOUT_DIRECTIONS):
        return None
    if names_another_instrument(clean):
        return None
    levels = _levels(clean)
    if levels["stop_loss"] is None and levels["tp1"] is None:
        return None
    return levels


def states_type_layout_direction(text: str) -> bool:
    """True if `text` has this layout's direction line ("Type: Sell").

    parser.parse_tp_sl_only refuses every older layout's direction but knows
    nothing of this one, so with TP/SL in Second Message on, a complete
    "Type: Sell / Entry: Now / TP.. / SL.." signal was read as levels-only
    and could be attached to an unrelated entry held on the same channel
    (TestGol, 2026-12-10). classify_and_parse asks this first."""
    return bool(text) and bool(_DIRECTION_RE.search(text.replace("*", "")))


# ── Market entry ─────────────────────────────────────────────────────────────
# "Entry: Now" (TestGol, 2026-12-10), or "Market" / "Market Price" / "Market
# Now": enter at the live price when the message is processed. The whole
# rest of the line must be the market word -- "Entry: Now or 3790" is not a
# market entry and is left alone.
_MARKET_ENTRY_RE = re.compile(
    r'^[ \t\xa0*_]*Entry(?:[ \t\xa0]*(?:Zone|Price|Area|Point))?' + _FILL
    + r'(?:Now|Market(?:[ \t\xa0]+(?:Price|Now|Execution|Order))?)[ \t\xa0.!]*$',
    re.IGNORECASE | re.MULTILINE,
)


def is_type_layout_market_signal(text: str) -> bool:
    """Shape only: a direction line AND an "Entry: Now"-style line."""
    if not text:
        return False
    clean = text.replace("*", "")
    return bool(_DIRECTION_RE.search(clean) and _MARKET_ENTRY_RE.search(clean))


def parse_type_layout_market_signal(text: str) -> Optional[dict]:
    """A complete signal in this layout whose entry is "Now"/"Market".

    Returns the parse_gold_signal() shape with entry_low and entry_high None
    and `entry_at_market: True`. The parser has no live price; scan_messages
    fills the entry from the bridge (signals/market_entry.py) before anything
    records or validates the signal, and drops it if there is no live price.
    Same strictness as the priced parser: XAUUSD only, and a stop loss and
    at least one take profit, or None."""
    if not is_type_layout_market_signal(text):
        return None
    clean = text.replace("*", "")
    if _ENTRY_RE.search(clean) or names_another_instrument(clean):
        return None
    levels = _levels(clean)
    if levels["stop_loss"] is None or levels["tp1"] is None:
        return None
    return {
        "direction": _DIRECTION_RE.search(clean).group(1).upper(),
        "entry_low": None,
        "entry_high": None,
        "entry_at_market": True,
        **levels,
    }
