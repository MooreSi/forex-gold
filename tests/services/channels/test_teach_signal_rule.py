"""Teaching the parser a channel's layout from one message on the Questions tab.

Until 2026-12-10 nothing in the app could create a learned parser rule. The
rule writer was deleted on 2026-08-26, and the Questions tab's "A new signal"
button posted `(channel, rule)` to `save_channel_learned_rule`, which takes six
arguments, so every click answered 500. The router test that should have
caught it mocked the controller with a two-argument lambda.

Now the operator types what the message means (direction, entry, stop,
targets) and the app builds the regex rule from the message ITSELF, with no
AI. Nothing is saved unless the rule reads those exact values back out of the
message it was built from.

The cases that matter here are the ones that would turn a wrong rule into a
trade: values that are not in the message, a signal that would fail
validation anyway, a rule that would fire on another instrument. Nothing here
places, closes or modifies an order.
"""
from __future__ import annotations

import json

import pytest

from backend.src.db import database as db
from backend.src.services.channels import teaching
from backend.src.services.channels.rule_builder import RuleBuildError, build_signal_rule
from backend.src.services.signals._learned_rules import (
    apply_learned_rule, parse_with_learned_rules,
)

# The user's channel, 2026-12-09, verbatim.
SIGNAL_1 = """#XAUUSD SIGNAL

Type:  Sell

Entry:       3777 / 3782

TP1: __  3770
TP2: __  3765
TP3: __. 3760
TP4: __. 3755

SL: __   3890

Trade with proper risk management."""
VALUES_1 = {"direction": "SELL", "entry_low": 3777, "entry_high": 3782,
            "stop_loss": 3890, "tps": [3770, 3765, 3760, 3755]}

SIGNAL_2 = """#XAUUSD SIGNAL

Type:  Sell

Entry:       3813 / 3818

TP1: __  3805
TP2: __  3800
TP3: __. 3790
TP4: __. 3785

SL: __   3830"""

# A layout no built-in parser reads: slashed labels, a bare "@" entry line,
# unnumbered targets, the direction after an emoji.
ODD = """XAUUSD 🔻 SELL
@ 2650.5 - 2655.5
T/P 2645
T/P 2640
S/L 2662"""
ODD_VALUES = {"direction": "SELL", "entry_low": 2650.5, "entry_high": 2655.5,
              "stop_loss": 2662, "tps": [2645, 2640]}


def _levels(p):
    return (p["direction"], p["entry_low"], p["entry_high"], p["stop_loss"],
            [p[f"tp{i}"] for i in range(1, 9) if p[f"tp{i}"] is not None])


# ── The builder ──────────────────────────────────────────────────────────────

def test_a_rule_built_from_one_message_reads_the_NEXT_one():
    """The whole point: taught once, the channel's next signal parses."""
    rule = build_signal_rule(SIGNAL_1, VALUES_1)
    assert _levels(apply_learned_rule(rule, SIGNAL_1)) == (
        "SELL", 3777.0, 3782.0, 3890.0, [3770.0, 3765.0, 3760.0, 3755.0])
    assert _levels(apply_learned_rule(rule, SIGNAL_2)) == (
        "SELL", 3813.0, 3818.0, 3830.0, [3805.0, 3800.0, 3790.0, 3785.0])


def test_a_layout_no_built_in_parser_reads_can_be_taught():
    rule = build_signal_rule(ODD, ODD_VALUES)
    later = ODD.replace("2650.5 - 2655.5", "2700 - 2705").replace(
        "2645", "2695").replace("2640", "2690").replace("2662", "2712")
    assert _levels(apply_learned_rule(rule, later)) == (
        "SELL", 2700.0, 2705.0, 2712.0, [2695.0, 2690.0])


def test_a_single_entry_price_is_taught_as_a_zero_width_zone():
    text = "GOLD\nBuy now\nEntry 2650\nTP 2660\nTP 2670\nSL 2640"
    rule = build_signal_rule(text, {"direction": "BUY", "entry_low": 2650,
                                    "entry_high": 2650, "stop_loss": 2640,
                                    "tps": [2660, 2670]})
    out = apply_learned_rule(rule, text.replace("2650", "2700"))
    assert (out["entry_low"], out["entry_high"]) == (2700.0, 2700.0)


def test_every_pattern_fits_the_stored_rule_limits():
    for text, values in ((SIGNAL_1, VALUES_1), (ODD, ODD_VALUES)):
        rule = build_signal_rule(text, values)
        assert all(len(p) <= 300 for p in rule.values())


@pytest.mark.parametrize("change,why", [
    ({"stop_loss": 3999}, "stop loss"),                  # not in the message
    ({"tps": [3770, 3765, 3761]}, "take profit"),        # one target misread
    ({"entry_high": 3783}, "entry"),                     # zone misread
    ({"direction": "BUY"}, "BUY"),                       # message says SELL
])
def test_values_the_message_does_not_say_are_refused(change, why):
    with pytest.raises(RuleBuildError) as e:
        build_signal_rule(SIGNAL_1, {**VALUES_1, **change})
    assert why.lower() in str(e.value).lower()


def test_a_signal_that_would_fail_validation_cannot_be_taught():
    # A SELL with its stop BELOW the zone: valid-looking numbers, wrong side.
    text = SIGNAL_1.replace("3890", "3700")
    with pytest.raises(RuleBuildError):
        build_signal_rule(text, {**VALUES_1, "stop_loss": 3700})


def test_a_message_with_no_buy_or_sell_word_cannot_be_taught():
    text = SIGNAL_1.replace("Sell", "Short")
    with pytest.raises(RuleBuildError) as e:
        build_signal_rule(text, VALUES_1)
    assert "buy or sell" in str(e.value).lower()


def test_a_learned_rule_never_fires_on_another_instrument(monkeypatch):
    rule = build_signal_rule(SIGNAL_1, VALUES_1)
    monkeypatch.setattr(db, "get_learned_parser_rules",
                        lambda ch: [{"pattern": json.dumps(rule)}])
    assert parse_with_learned_rules(SIGNAL_2, "Chan") is not None
    assert parse_with_learned_rules(SIGNAL_2.replace("#XAUUSD", "#EURUSD"), "Chan") is None


# ── The service: a Questions-tab row in, a saved rule out ────────────────────

def _pending_row(text, channel="TypeChannel", tg_id="tg-77"):
    rid = db.save_unrecognised_message(channel, tg_id, text)
    return rid


def _row(rid):
    with db.db() as conn:
        return dict(conn.execute(
            "SELECT * FROM channel_unrecognised_messages WHERE id=?", (rid,)).fetchone())


def test_teaching_saves_the_rule_for_the_ROWS_channel_and_resolves_it(fresh_db):
    rid = _pending_row(SIGNAL_1)
    out = teaching.teach_signal_rule(rid, VALUES_1)

    assert out["ok"] is True
    rules = db.get_learned_parser_rules("TypeChannel")
    assert len(rules) == 1 and rules[0]["source_msg_id"] == "tg-77"
    assert _row(rid)["status"] == "resolved"
    # ...and the channel's next message now parses through it.
    assert _levels(parse_with_learned_rules(SIGNAL_2, "TypeChannel"))[3] == 3830.0
    assert parse_with_learned_rules(SIGNAL_2, "SomeOtherChannel") is None


def test_a_rule_that_cannot_be_built_saves_nothing_and_leaves_the_question_open(fresh_db):
    rid = _pending_row(SIGNAL_1)
    out = teaching.teach_signal_rule(rid, {**VALUES_1, "stop_loss": 3999})

    assert out["ok"] is False and "stop loss" in out["error"].lower()
    assert db.get_learned_parser_rules("TypeChannel") == []
    assert _row(rid)["status"] == "pending"


def test_an_unknown_row_is_refused(fresh_db):
    out = teaching.teach_signal_rule(999_999, VALUES_1)
    assert out["ok"] is False
    assert db.get_learned_parser_rules("TypeChannel") == []


def test_a_zone_rule_never_splits_a_later_single_price_into_a_zone():
    """An empty-matchable separator would read "Entry: 3777" as 7 to 377."""
    rule = build_signal_rule(SIGNAL_1, VALUES_1)
    single = SIGNAL_2.replace("3813 / 3818", "3813")
    out = apply_learned_rule(rule, single)
    assert out is None or (out["entry_low"], out["entry_high"]) == (3813.0, 3813.0)
