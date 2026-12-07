"""Parsing tab: log the Telegram reader in and point its slots at channels.

The React port shipped without the NiceGUI login wizard, so an install with no
Telethon session could never connect or add a channel (bugs/074). These routes
are that wizard's API: send code, verify code, 2FA password, disconnect, reset
session, list groups, assign a group to a slot.

A refusal from the reader (`{"error": ...}`) is a 409 carrying the reader's
own message: it is what tells the user what to fix.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.src.api.deps import reader as reader_dep
from backend.src.api.errors import Refusal
from backend.src.controllers import telegram_login_controller as login_ctl

router = APIRouter(prefix="/api/parsing/reader", tags=["parsing"])


class CodeBody(BaseModel):
    code: str


class PasswordBody(BaseModel):
    password: str


class AssignBody(BaseModel):
    slot: int
    group_id: int
    group_name: str


def _answer(result: dict) -> dict:
    if isinstance(result, dict) and result.get("error"):
        raise Refusal(str(result["error"]))
    return result


@router.post("/send-code")
async def send_code(rdr: Any = Depends(reader_dep)) -> dict:
    return _answer(await login_ctl.send_code(rdr))


@router.post("/verify-code")
async def verify_code(body: CodeBody, rdr: Any = Depends(reader_dep)) -> dict:
    return _answer(await login_ctl.verify_code(rdr, body.code))


@router.post("/verify-2fa")
async def verify_2fa(body: PasswordBody, rdr: Any = Depends(reader_dep)) -> dict:
    return _answer(await login_ctl.verify_2fa(rdr, body.password))


@router.post("/disconnect")
async def disconnect(rdr: Any = Depends(reader_dep)) -> dict:
    return _answer(await login_ctl.disconnect(rdr))


@router.post("/reset-session")
async def reset_session(rdr: Any = Depends(reader_dep)) -> dict:
    """Log out and delete the session file. The next login needs a new code."""
    return _answer(await login_ctl.reset_session(rdr))


@router.get("/groups")
async def groups(rdr: Any = Depends(reader_dep)) -> dict:
    return {"groups": await login_ctl.list_groups(rdr)}


@router.post("/assign")
async def assign(body: AssignBody, rdr: Any = Depends(reader_dep)) -> dict:
    return _answer(await login_ctl.assign_group(rdr, body.slot, body.group_id, body.group_name))
