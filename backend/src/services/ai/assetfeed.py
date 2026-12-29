"""Daily AssetFeed numbers about gold, as optional context for AI Analysis.

Off unless the ASSETFEED_API_KEY environment variable is set. The lines go into
the market-analysis prompt and nowhere else: nothing on the order path reads
them. Like the rest of that prompt's evidence they are optional, so any failure
means fewer lines, never a failed analysis.

Endpoint and fields:
https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=forex-gold
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date

import httpx

log = logging.getLogger(__name__)

_URL = "https://api.assetfeed.com/api/v2/get_chart_data"
# Printed under the answer whenever the lines below went into the prompt.
SOURCE_LINE = (
    "Gold mention and sentiment data: AssetFeed (https://assetfeed.com/"
    "market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations"
    "&utm_content=forex-gold)"
)
# Window lengths the chart endpoint accepts.
_DAY_CHOICES = (3, 7, 14, 30, 90, 180, 365)


def _days() -> int:
    """ASSETFEED_DAYS, or 7 when it is unset or not an accepted length."""
    raw = os.environ.get("ASSETFEED_DAYS", "").strip()
    if not raw:
        return 7
    if raw.isdigit() and int(raw) in _DAY_CHOICES:
        return int(raw)
    log.warning("ASSETFEED_DAYS=%s is not one of %s, using 7",
                raw, ", ".join(map(str, _DAY_CHOICES)))
    return 7


def _refusal(response: httpx.Response | None, days: int) -> str:
    """What to tell the user about a refused request, or "" for other failures."""
    status = getattr(response, "status_code", None)
    if status == 401:
        return "the key was not accepted, check ASSETFEED_API_KEY"
    if status == 403 and "tier_restricted" in response.text:
        return (f"this key does not include {days} days of history, "
                "set ASSETFEED_DAYS to 7")
    if status == 403:
        return "the key was refused, check ASSETFEED_API_KEY"
    if status in (402, 429):
        return "this key has no requests left for now, try again later"
    return ""


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=8)


async def _series(client: httpx.AsyncClient, key: str, kind: str,
                  days: int) -> dict:
    """{date: value} for one kind; a null value stays None. {} on any failure."""
    try:
        r = await client.get(
            _URL,
            params={"class": "commodity", "identifier": "gold",
                    "kind": kind, "days": days},
            headers={"Authorization": f"Bearer {key}"},
        )
        r.raise_for_status()
        return {date.fromisoformat(p["date"]): p["value"]
                for p in r.json()["data"]["series"]}
    except Exception as e:
        response = getattr(e, "response", None)
        status = getattr(response, "status_code", "")
        log.warning("AssetFeed %s unavailable: %s %s %s",
                    kind, type(e).__name__, status, _refusal(response, days))
        return {}


async def gold_lines() -> list[str]:
    """Prompt lines for the days that have arrived, or [] when there are none.

    No averages, ratios or spike flags: mention counts fall at weekends, so
    each day is shown with its weekday and left for the model to read.
    """
    key = os.environ.get("ASSETFEED_API_KEY", "").strip()
    if not key:
        return []
    days = _days()
    async with _client() as client:
        mentions, index = await asyncio.gather(
            _series(client, key, "mentions", days),
            _series(client, key, "index", days),
        )
    if all(v is None for v in [*mentions.values(), *index.values()]):
        return []

    lines = [
        "",
        "Gold in public posts, counted by AssetFeed, one row per UTC day. The "
        "last row is the latest day available and can be a day or two old. "
        "Background only: not a price and not a trading signal.",
        "Sentiment runs from 0 (very bearish) to 100 (very bullish). Mention "
        "counts usually differ between weekdays and weekends.",
    ]
    for day in sorted(mentions.keys() | index.keys())[-days:]:
        count, mood = mentions.get(day), index.get(day)
        counted = "mentions: no reading" if count is None else f"{count} mentions"
        felt = ("sentiment: too few posts to tell" if mood is None
                else f"sentiment {mood}")
        lines.append(f"  {day:%a} {day.isoformat()}: {counted}, {felt}")
    return lines
