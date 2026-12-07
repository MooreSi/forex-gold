"""The Parsing tab's Telegram login and channel picker (bugs/074).

One forward per operation to `services/telegram/login.py`, which holds the
checks and the order of the reader calls.
"""
from __future__ import annotations

from typing import Any

from backend.src.services.telegram import login as _login

__all__ = ["send_code", "verify_code", "verify_2fa", "disconnect",
           "reset_session", "list_groups", "assign_group"]


async def send_code(reader: Any) -> dict:
    return await _login.send_code(reader)


async def verify_code(reader: Any, code: str) -> dict:
    return await _login.verify_code(reader, code)


async def verify_2fa(reader: Any, password: str) -> dict:
    return await _login.verify_2fa(reader, password)


async def disconnect(reader: Any) -> dict:
    return await _login.disconnect(reader)


async def reset_session(reader: Any) -> dict:
    return await _login.reset_session(reader)


async def list_groups(reader: Any) -> list[dict]:
    return await _login.list_groups(reader)


async def assign_group(reader: Any, slot: int, group_id: int, group_name: str) -> dict:
    return await _login.assign_group(reader, slot, group_id, group_name)
