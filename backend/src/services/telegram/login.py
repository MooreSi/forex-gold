"""Logging the Telegram reader in, and pointing its slots at channels.

The dashboard's half of the reader's auth state machine (bugs/074). The NiceGUI
page that drove `send_code` / `verify_code` / `verify_2fa` and the group picker
was deleted with the React port and nothing replaced it, so an install with no
Telethon session file could never connect. The reader's own methods are
unchanged; this module is what the API reaches them through.

Every function answers a plain dict. `{"error": ...}` is a refusal meant for
the user, in the reader's own vocabulary, and the router turns it into one.
"""
from __future__ import annotations

from typing import Any

from backend.src.config import load as _load_yaml_config
from backend.src.services.telegram.reader_common import _NUM_SLOTS

NOT_RUNNING = "The Telegram reader is not running on this machine."

_SETUP_HINT = "Settings → Connections → Telegram reader"


def _load_config() -> dict:
    """Re-read config.yaml. The reader was built at startup; the user may have
    saved the three fields a minute ago and not restarted."""
    return _load_yaml_config()


def _has(reader: Any, method: str) -> bool:
    # FakeTelegramReader (debug mode) carries none of the auth methods.
    return reader is not None and callable(getattr(reader, method, None))


async def send_code(reader: Any) -> dict:
    """Ask Telegram to send a login code, using the saved credentials."""
    if not _has(reader, "send_code"):
        return {"error": NOT_RUNNING}
    cfg = _load_config()
    raw_id = str(cfg.get("telegram_api_id") or "").strip()
    api_hash = str(cfg.get("telegram_api_hash") or "").strip()
    phone = str(cfg.get("telegram_phone") or "").strip()
    if not raw_id.isdigit():
        return {"error": f"Save a numeric API ID in {_SETUP_HINT} first."}
    if not api_hash:
        return {"error": f"Save the API hash in {_SETUP_HINT} first."}
    if not phone:
        return {"error": f"Save your phone number in {_SETUP_HINT} first."}
    return await reader.send_code(phone, api_id_override=int(raw_id),
                                  api_hash_override=api_hash)


async def verify_code(reader: Any, code: str) -> dict:
    if not _has(reader, "verify_code"):
        return {"error": NOT_RUNNING}
    return await reader.verify_code(str(code or "").strip())


async def verify_2fa(reader: Any, password: str) -> dict:
    if not _has(reader, "verify_2fa"):
        return {"error": NOT_RUNNING}
    return await reader.verify_2fa(password or "")


async def disconnect(reader: Any) -> dict:
    if not _has(reader, "disconnect"):
        return {"error": NOT_RUNNING}
    await reader.disconnect()
    return {"ok": True}


async def reset_session(reader: Any) -> dict:
    """Log out and delete the session file. The next login needs a new code."""
    if not _has(reader, "reset_session"):
        return {"error": NOT_RUNNING}
    await reader.reset_session()
    return {"ok": True}


async def list_groups(reader: Any) -> list[dict]:
    """The chats this account can see, users excluded. Empty when not
    connected: the reader answers [] rather than raising."""
    if not _has(reader, "get_groups"):
        return []
    return await reader.get_groups()


async def assign_group(reader: Any, slot: int, group_id: int, group_name: str) -> dict:
    """Point one reader slot at a group and start listening to it.

    Persisted before the listener starts, so a restart restores the slot even
    when starting it failed (the old page did the same three steps in this
    order).
    """
    if not _has(reader, "select_group"):
        return {"error": NOT_RUNNING}
    if not 1 <= int(slot) <= _NUM_SLOTS:
        return {"error": f"Slot must be between 1 and {_NUM_SLOTS}."}
    selected = await reader.select_group(int(group_id), group_name, int(slot))
    reader.save_group_selections()
    started = await reader.start_listener(int(slot))
    return {**selected, **started}
