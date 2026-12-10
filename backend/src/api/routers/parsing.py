"""Parsing tab — what the Telegram reader sees, and the rules it parses by.

The one outbound action in the whole layer lives behind this domain
(`telegram_controller.send_message`) and is deliberately NOT exposed here: the
Parsing tab reads and configures, it does not post.

**The settings section is the part with a history.** This tab shipped from the
2026-08-25 upstream merge with its settings body parked in a function nothing
called. Every switch vanished from the UI while staying fully wired in the
backend, so `immediate_market_entry` could not be turned on and a bare
"Buy Now" signal was missed. Nothing went red, because the render test pinned
the auth wizard instead of the settings. The switches are data now
(`frontend/src/components/parsing/content/settings.ts`) and the tab's test
counts them.
"""
from __future__ import annotations

import logging
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.src.api.deps import reader as reader_dep
from backend.src.controllers import engines_controller as engines_ctl
from backend.src.controllers import telegram_controller as tg_ctl

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/parsing", tags=["parsing"])

# The two numeric settings that sit beside the switches. Clamped to the same
# bounds the page enforced, here rather than in the browser: a value the engine
# would reject must not be accepted and then silently ignored.
MATCH_WINDOW_BOUNDS = (1, 3600)
FALLBACK_SL_BOUNDS = (1.0, 1000.0)


class SettingsUpdate(BaseModel):
    """A partial write. Only the keys present are changed, because the switches
    save one at a time and a whole-object write would race the poll."""
    model_config = {"extra": "allow"}


class LexiconUpdate(BaseModel):
    category: str
    phrases: list[str]


class ChannelParserUpdate(BaseModel):
    channel: str
    enabled: bool


class UnrecognisedResolution(BaseModel):
    row_id: int
    status: str


class TeachSignal(BaseModel):
    """What an unread message meant, typed by the operator. The message text
    and its channel are NOT here: the service reads them from the stored row,
    so what is learned is what the channel sent."""
    row_id: int
    direction: Literal["BUY", "SELL"]
    entry_low: float
    entry_high: Optional[float] = None
    stop_loss: float
    tps: list[float] = Field(min_length=1, max_length=8)


def _clamp(value: Any, low, high, fallback):
    try:
        return type(low)(max(low, min(high, type(low)(value))))
    except (TypeError, ValueError):
        return fallback


@router.get("/state")
async def state(rdr: Any = Depends(reader_dep)) -> dict:
    """Everything the tab renders, in one read."""
    status = await tg_ctl.get_reader_status(rdr) if rdr is not None else {}
    channels = tg_ctl.get_telegram_channel_names()
    return {
        "reader": status,
        "configured": tg_ctl.reader_is_configured(status),
        "settings": tg_ctl.get_risk_settings(),
        # The live-execution gates at the top of this tab write THIS node's row
        # and do not travel between nodes, so the tab has to say which node it
        # is setting when the other one is the trader.
        "control_target": engines_ctl.control_target(),
        "lexicons": tg_ctl.get_all_lexicons(),
        "lexicon_labels": tg_ctl.LEXICON_LABELS,
        "lexicon_help": tg_ctl.LEXICON_HELP,
        "channels": [
            {"name": name,
             "parser": tg_ctl.get_channel_parser_config(name) or {}}
            for name in channels
        ],
    }


@router.get("/messages")
async def messages(limit: int = Query(100, ge=1, le=500)) -> dict:
    """The stored feed. Separate from /state because it is the big payload and
    the settings above it do not need re-reading to scroll it."""
    rows, total = tg_ctl.fetch_stored_messages(limit)
    return {"messages": rows, "total": total}


@router.get("/unrecognised")
async def unrecognised(limit: int = Query(20, ge=1, le=200)) -> dict:
    """Messages the parser could not read, waiting for someone to say what they
    were."""
    return {"pending": await tg_ctl.get_pending_unrecognised(limit)}


@router.put("/settings")
async def update_settings(body: SettingsUpdate) -> dict:
    """Write one or more parsing switches.

    Clamped here, not in the browser. A match window of 99,999 seconds accepted
    by the UI and rejected by the engine is a setting the operator believes is
    on and that does nothing.
    """
    fields = dict(body.model_dump())
    if "lk_second_message_match_window_sec" in fields:
        fields["lk_second_message_match_window_sec"] = _clamp(
            fields["lk_second_message_match_window_sec"], *MATCH_WINDOW_BOUNDS, 300)
    if "lk_fallback_sl_pips" in fields:
        fields["lk_fallback_sl_pips"] = _clamp(
            fields["lk_fallback_sl_pips"], *FALLBACK_SL_BOUNDS, 50.0)
    tg_ctl.update_risk_settings(fields)
    return tg_ctl.get_risk_settings()


@router.put("/lexicon")
async def set_lexicon(body: LexiconUpdate) -> dict:
    tg_ctl.set_lexicon(body.category, body.phrases)
    return tg_ctl.get_all_lexicons()


@router.put("/channel-parser")
async def set_channel_parser(body: ChannelParserUpdate) -> dict:
    """Switch one channel's parser on or off.

    One controller call. This used to read the config here and hand the merged
    dict back as the writer's SECOND POSITIONAL ARGUMENT -- and the writer
    takes six, so every checkbox on Parsing -> Channels raised TypeError and
    answered 500 (owner report, 2026-09-21). Merging is the service's job; the
    router forwards and returns what it wrote.
    """
    return tg_ctl.set_channel_parser_enabled(body.channel, body.enabled)


@router.post("/unrecognised/resolve")
async def resolve_unrecognised(body: UnrecognisedResolution) -> dict:
    """Close a question without teaching anything ("Not a signal").

    Until 2026-12-10 this also took a `rule` and forwarded it to a function
    that wanted six arguments, so every teach click answered 500. Teaching is
    /unrecognised/teach now.
    """
    tg_ctl.update_unrecognised_message(body.row_id, status=body.status)
    return {"ok": True}


@router.post("/unrecognised/teach")
async def teach_unrecognised(body: TeachSignal) -> dict:
    """Teach the parser this message's layout from what it meant.

    Answers {"ok": false, "error": ...} rather than an HTTP error when the
    rule cannot be built: that is the operator's answer to act on, not a
    fault. Nothing is saved and the question stays open in that case.
    """
    return tg_ctl.teach_signal_rule(body.row_id, body.model_dump(exclude={"row_id"}))
