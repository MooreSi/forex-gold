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

from backend.src.services.signals._tp_autocorrect import _autocorrect_tps
from backend.src.services.signals.parser import _f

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

# Instrument guard. Two currency codes side by side name a pair; anything
# other than XAU+USD is another instrument and is refused.
_CCY = {
    "USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "XAU", "XAG",
    "SGD", "HKD", "CNH", "ZAR", "MXN", "TRY", "SEK", "NOK", "PLN", "BTC", "ETH",
}
_PAIR_RE = re.compile(r'\b([A-Z]{3})[ \t\xa0]*/?[ \t\xa0]*([A-Z]{3})\b')
_OTHER_INSTRUMENT_RE = re.compile(
    r'\b(?:US30|US100|US500|NAS100|NASDAQ|SPX500|SP500|SPX|GER30|GER40|DE40|DAX|'
    r'UK100|FTSE|JP225|NIKKEI|USOIL|UKOIL|WTI|BRENT|SILVER|BITCOIN)\b'
)


def is_type_layout_signal(text: str) -> bool:
    """True if `text` has this layout's shape: a direction label line AND an
    Entry line with a price. Shape only -- a message that passes here but
    does not parse is what the Unrecognised queue is for."""
    if not text:
        return False
    clean = text.replace("*", "")
    return bool(_DIRECTION_RE.search(clean) and _ENTRY_RE.search(clean))


def _names_another_instrument(text: str) -> bool:
    upper = text.upper()
    if _OTHER_INSTRUMENT_RE.search(upper):
        return True
    for a, b in _PAIR_RE.findall(upper):
        if a in _CCY and b in _CCY and a + b != "XAUUSD":
            return True
    return False


def parse_type_layout_signal(text: str) -> Optional[dict]:
    """Parse one message in this layout. Returns a parse_gold_signal()-shaped
    dict, or None if it is not a complete XAUUSD signal."""
    if not is_type_layout_signal(text):
        return None
    clean = text.replace("*", "")
    if _names_another_instrument(clean):
        return None

    direction = _DIRECTION_RE.search(clean).group(1).upper()
    em = _ENTRY_RE.search(clean)
    a = _f(em.group(1))
    b = _f(em.group(2)) if em.group(2) else a
    entry_low, entry_high = min(a, b), max(a, b)

    sl_m = _SL_RE.search(clean)
    if not sl_m:
        return None
    stop_loss = _f(sl_m.group(1))

    tps: list[float] = []
    for tm in _TP_RE.finditer(clean):
        v = _f(tm.group(1))
        if v not in tps:
            tps.append(v)
    tps = tps[:8]
    if not tps:
        return None

    raw = {
        "direction": direction,
        "entry_low": entry_low,
        "entry_high": entry_high,
        "stop_loss": stop_loss,
    }
    for i in range(1, 9):
        raw[f"tp{i}"] = tps[i - 1] if i <= len(tps) else None
    return _autocorrect_tps(direction, entry_low, entry_high, raw)
