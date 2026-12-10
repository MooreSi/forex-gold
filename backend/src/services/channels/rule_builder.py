"""Build a learned parser rule from one message and what the operator says it means.

The Questions tab (Parsing page) lists messages no parser could read. For a
message the operator says is a new signal, they type its direction, entry,
stop and targets; this module finds those values IN the message and writes a
rule out of the labels in front of them ("Entry:", "TP1: __", "S/L") -- the
same five-pattern JSON shape `_learned_rules.apply_learned_rule` has always
run, ahead of every built-in parser, for that channel only.

Deterministic, no AI. It replaces `channels/rule_generator.py`, the AI-backed
writer deleted on 2026-08-26 without ever having been called.

Three refusals keep a wrong rule from becoming a wrong trade:
  * the values must pass `validate_signal` -- an operator cannot teach a SELL
    whose stop is under its zone;
  * every value must appear in the message, and the BUY/SELL word must too;
  * the finished rule must read back EXACTLY the values it was built from
    (to 0.011, the tolerance the deleted writer used). A label that also
    matches some other number, or targets labelled inconsistently, fail
    here rather than in a live scan.

A label is the text immediately in front of a value on its line, generalised:
letters stay literal (case-insensitive at run time), digit runs become \\d+,
and any run of other characters becomes "any non-alphanumerics on this line".
That is what lets "TP1: __  3770" teach a pattern that also reads
"TP3: __. 3760".
"""
from __future__ import annotations

import re
from typing import Optional

from backend.src.services.signals._learned_rules import (
    _RULE_PATTERN_MAX_LEN, apply_learned_rule,
)
from backend.src.services.signals.parser import validate_signal

_TOLERANCE = 0.011
_NUM_RE = re.compile(r'\d+(?:\.\d+)?')
_NUM = r'(\d+(?:\.\d+)?)'
_PUNCT = r'[^A-Za-z0-9\n]*'
_PUNCT_REQUIRED = r'[^A-Za-z0-9\n]+'
# The last one or two words in front of a value, with what follows them.
_LABEL_TAIL_RE = re.compile(r'(?:[A-Za-z]+[^A-Za-z\n]*){1,2}$')
_TOKEN_RE = re.compile(r'[A-Za-z]+|\d+|[^A-Za-z0-9]+')
_DIRECTION_WORD_RE = re.compile(r'\b(BUY|SELL)\b', re.IGNORECASE)


class RuleBuildError(ValueError):
    """The rule cannot be built or does not read the message back. The
    message says why, in words the operator can act on."""


def _generalise(fragment: str, punct: str = _PUNCT) -> str:
    out = []
    for tok in _TOKEN_RE.findall(fragment):
        if tok.isalpha():
            out.append(re.escape(tok))
        elif tok.isdigit():
            out.append(r'\d+')
        elif not out or out[-1] != punct:
            out.append(punct)
    return "".join(out)


def _label(text: str, pos: int) -> str:
    """Pattern for the label in front of position `pos` on its line. Anchored
    on a word boundary when it starts with a word, on the line start when
    the value has no word in front of it at all."""
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos]
    tail = _LABEL_TAIL_RE.search(prefix)
    if tail:
        return r'\b' + _generalise(tail.group(0))
    return r'(?:^|\n)' + _generalise(prefix)


def _numbers(text: str) -> list[tuple[float, int, int]]:
    return [(float(m.group(0)), m.start(), m.end()) for m in _NUM_RE.finditer(text)]


def _close(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(a - b) <= _TOLERANCE


def _first_reading(text: str, candidates: list[str], want) -> Optional[str]:
    """The first candidate pattern whose FIRST match in the whole text reads
    `want` -- not merely one that matches somewhere."""
    for pattern in candidates:
        if len(pattern) > _RULE_PATTERN_MAX_LEN:
            continue
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if m and want(m):
            return pattern
    return None


def _direction_pattern(text: str, direction: str) -> str:
    words = [m for m in _DIRECTION_WORD_RE.finditer(text)]
    if not words:
        raise RuleBuildError("The message never says BUY or SELL, so a rule cannot "
                             "tell which way a later signal goes.")
    if not any(m.group(1).upper() == direction for m in words):
        raise RuleBuildError(f"The message does not say {direction}.")
    candidates = [_label(text, m.start()) + r'(BUY|SELL)\b'
                  for m in words if m.group(1).upper() == direction]
    found = _first_reading(text, candidates, lambda m: m.group(1).upper() == direction)
    if not found:
        raise RuleBuildError("The BUY/SELL word could not be told apart from the "
                             "rest of the message.")
    return found


def _entry_pattern(text: str, nums, low: float, high: float) -> str:
    candidates = []
    if _close(low, high):
        for v, s, _e in nums:
            if _close(v, low):
                # Two groups, one number: apply_learned_rule wants a zone.
                candidates.append(_label(text, s) + r'(?=' + _NUM + r')' + _NUM)
        want = lambda m: _close(float(m.group(1)), low) and _close(float(m.group(2)), low)
    else:
        for (v1, s1, e1), (v2, s2, _e2) in zip(nums, nums[1:]):
            between = text[e1:s2]
            if "\n" in between:
                continue
            if {round(v1, 2), round(v2, 2)} == {round(low, 2), round(high, 2)}:
                # The separator must match at least one character: an empty
                # one would let a later single price "3777" split into a zone
                # of 377 and 7.
                candidates.append(_label(text, s1) + _NUM
                                  + _generalise(between, _PUNCT_REQUIRED) + _NUM)
        want = lambda m: (_close(min(float(m.group(1)), float(m.group(2))), low)
                          and _close(max(float(m.group(1)), float(m.group(2))), high))
    found = _first_reading(text, candidates, want)
    if not found:
        raise RuleBuildError("The entry you gave is not in the message as written "
                             "(both prices must sit side by side on one line).")
    return found


def _sl_pattern(text: str, nums, sl: float) -> str:
    candidates = [_label(text, s) + _NUM for v, s, _e in nums if _close(v, sl)]
    found = _first_reading(text, candidates, lambda m: _close(float(m.group(1)), sl))
    if not found:
        raise RuleBuildError("The stop loss you gave is not in the message, or "
                             "nothing in front of it marks it as the stop.")
    return found


def _tp_pattern(text: str, nums, tps: list[float]) -> str:
    first = [s for v, s, _e in nums if _close(v, tps[0])]
    for s in first:
        pattern = _label(text, s) + _NUM
        if len(pattern) > _RULE_PATTERN_MAX_LEN:
            continue
        read = []
        for m in re.finditer(pattern, text, re.IGNORECASE | re.DOTALL):
            v = float(m.group(1))
            if v not in read:
                read.append(v)
        if len(read) == len(tps) and all(_close(a, b) for a, b in zip(read, tps)):
            return pattern
    raise RuleBuildError("The take profits you gave could not all be read with one "
                         "label: check each is in the message, in the same order, "
                         "and labelled the same way.")


def build_signal_rule(text: str, values: dict) -> dict:
    """The rule for `text`, given what it means. Raises RuleBuildError."""
    try:
        direction = str(values["direction"]).upper()
        low = float(values["entry_low"])
        high = float(values.get("entry_high") if values.get("entry_high") is not None
                     else values["entry_low"])
        sl = float(values["stop_loss"])
        tps = [float(t) for t in values.get("tps") or []][:8]
    except (KeyError, TypeError, ValueError):
        raise RuleBuildError("Direction, entry, stop loss and at least one take "
                             "profit are all needed.") from None
    low, high = min(low, high), max(low, high)
    if not tps:
        raise RuleBuildError("At least one take profit is needed.")
    errors = validate_signal(direction, low, high, sl, *tps)
    if errors:
        raise RuleBuildError("Not a valid signal: " + "; ".join(errors) + ".")

    nums = _numbers(text or "")
    direction_p = _direction_pattern(text, direction)
    rule = {
        "gate_pattern": direction_p,
        "direction_pattern": direction_p,
        "entry_pattern": _entry_pattern(text, nums, low, high),
        "sl_pattern": _sl_pattern(text, nums, sl),
        "tp_pattern": _tp_pattern(text, nums, tps),
    }

    read = apply_learned_rule(rule, text)
    got = None if read is None else [read[f"tp{i}"] for i in range(1, 9)
                                     if read[f"tp{i}"] is not None]
    if (read is None or read["direction"] != direction
            or not _close(read["entry_low"], low) or not _close(read["entry_high"], high)
            or not _close(read["stop_loss"], sl) or len(got) != len(tps)
            or not all(_close(a, b) for a, b in zip(got, tps))):
        raise RuleBuildError("The rule does not read this message back as the values "
                             "you gave, so it was not saved.")
    return rule
