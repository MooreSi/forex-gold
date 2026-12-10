"""Teach the parser a channel's layout from one Questions-tab message.

The operator says what an unread message meant -- direction, entry, stop,
targets -- and this saves a learned parser rule for that message's channel,
then marks the question resolved. See rule_builder.py for how the rule is
made and the three ways it refuses.

Two choices that matter:
  * The text and the channel come from the stored row, never from the
    browser. What gets learned is what the channel actually sent, and a rule
    lands on the channel that sent it.
  * The rule is saved BEFORE the row is resolved. The other order, with a
    failed write in between, would lose the question and the rule together.
    A rule that cannot be built saves nothing and leaves the question open,
    so the operator sees why and can try again.

Nothing here places, closes or modifies an order. The message being taught
from is NOT executed: a rule applies to the channel's later messages.
"""
from __future__ import annotations

import json
import logging

from backend.src.services.channels import learned_rules_repo as _rules
from backend.src.services.channels import unrecognised_repo as _unrecognised
from backend.src.services.channels.rule_builder import RuleBuildError, build_signal_rule

log = logging.getLogger(__name__)

RULE_TYPE = "ai_derived_parser"   # the type parse_with_learned_rules reads


def teach_signal_rule(row_id: int, values: dict) -> dict:
    """{"ok": True, "rule_id": n} or {"ok": False, "error": "<why>"}."""
    row = _unrecognised.get_unrecognised_message(row_id)
    if not row:
        return {"ok": False, "error": "That message is no longer waiting."}
    channel = row.get("channel_name") or ""
    text = row.get("raw_text") or ""
    if not channel or not text:
        return {"ok": False, "error": "That message has no channel or no text."}
    try:
        rule = build_signal_rule(text, values)
    except RuleBuildError as e:
        return {"ok": False, "error": str(e)}

    rule_id = _rules.save_channel_learned_rule(
        channel, RULE_TYPE, json.dumps(rule), "parse_signal",
        "Taught on the Questions tab", source_msg_id=row.get("tg_message_id"),
    )
    _unrecognised.update_unrecognised_message(
        row_id, resolution=f"taught rule #{rule_id}", status="resolved",
    )
    log.info("[Teach] %s: learned parser rule #%s from message %s",
             channel, rule_id, row.get("tg_message_id"))
    return {"ok": True, "rule_id": rule_id}
