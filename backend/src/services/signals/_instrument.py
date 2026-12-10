"""Does a message name an instrument other than gold?

Shared by the Type-layout parser and the learned-rule parser. Both read a
layout by its labels rather than by a gold-specific trigger word, so the same
layout posted for EURUSD would otherwise parse as a gold signal at EURUSD
prices. Lives on its own so `_learned_rules` can use it: `type_layout`
imports `parser`, which imports `_learned_rules`, so the guard cannot live in
either of the first two.

Refusing is the safe direction. A refused message falls through to the AI
fallback and the Unrecognised queue, exactly as any unread message does.
"""
from __future__ import annotations

import re

# Two currency codes side by side name a pair; anything other than XAU+USD is
# another instrument.
_CCY = {
    "USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "XAU", "XAG",
    "SGD", "HKD", "CNH", "ZAR", "MXN", "TRY", "SEK", "NOK", "PLN", "BTC", "ETH",
}
_PAIR_RE = re.compile(r'\b([A-Z]{3})[ \t\xa0]*/?[ \t\xa0]*([A-Z]{3})\b')
_OTHER_INSTRUMENT_RE = re.compile(
    r'\b(?:US30|US100|US500|NAS100|NASDAQ|SPX500|SP500|SPX|GER30|GER40|DE40|DAX|'
    r'UK100|FTSE|JP225|NIKKEI|USOIL|UKOIL|WTI|BRENT|SILVER|BITCOIN)\b'
)


def names_another_instrument(text: str) -> bool:
    upper = (text or "").upper()
    if _OTHER_INSTRUMENT_RE.search(upper):
        return True
    for a, b in _PAIR_RE.findall(upper):
        if a in _CCY and b in _CCY and a + b != "XAUUSD":
            return True
    return False
