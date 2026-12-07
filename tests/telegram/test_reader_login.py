"""Logging the Telegram reader in from the dashboard (bugs/074).

The React port deleted the NiceGUI login wizard and nothing replaced it, so an
install with no Telethon session file could never connect, list its groups or
assign a channel. These pin the service the new Parsing-tab card calls.

No Telegram traffic: the reader here is a recording fake, and the one test that
uses the real `TelegramReader` swaps its client factory for a stub.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.src.services.telegram import login


class _Reader:
    """Records what the service asked of it, in order."""

    def __init__(self, groups=None, result=None):
        self.calls: list[tuple] = []
        self._groups = groups or []
        self._result = result or {"auth_state": "awaiting_code"}

    async def send_code(self, phone, api_id_override=None, api_hash_override=None):
        self.calls.append(("send_code", phone, api_id_override, api_hash_override))
        return self._result

    async def verify_code(self, code):
        self.calls.append(("verify_code", code))
        return self._result

    async def verify_2fa(self, password):
        self.calls.append(("verify_2fa", password))
        return self._result

    async def disconnect(self):
        self.calls.append(("disconnect",))

    async def reset_session(self):
        self.calls.append(("reset_session",))

    async def get_groups(self):
        self.calls.append(("get_groups",))
        return self._groups

    async def select_group(self, group_id, group_name, slot):
        self.calls.append(("select_group", group_id, group_name, slot))
        return {"slot": slot, "group_id": group_id, "group_name": group_name}

    def save_group_selections(self):
        self.calls.append(("save_group_selections",))

    async def start_listener(self, slot):
        self.calls.append(("start_listener", slot))
        return {"listener_active": True, "slot": slot}


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def saved(monkeypatch):
    cfg = {"telegram_api_id": "123456", "telegram_api_hash": "abcdef", "telegram_phone": "+447700900123"}
    monkeypatch.setattr(login, "_load_config", lambda: dict(cfg))
    return cfg


def test_send_code_uses_the_credentials_saved_in_settings(saved):
    rdr = _Reader()

    out = _run(login.send_code(rdr))

    assert rdr.calls == [("send_code", "+447700900123", 123456, "abcdef")]
    assert out == {"auth_state": "awaiting_code"}


def test_send_code_reads_the_config_at_the_time_of_the_click(saved):
    """The user saves the three fields then clicks Send code without a restart.
    A value captured at startup would be the empty one."""
    rdr = _Reader()
    saved["telegram_phone"] = "+15550001111"

    _run(login.send_code(rdr))

    assert rdr.calls[0][1] == "+15550001111"


@pytest.mark.parametrize("missing, message", [
    ("telegram_api_id", "API ID"),
    ("telegram_api_hash", "API hash"),
    ("telegram_phone", "phone"),
])
def test_send_code_names_the_missing_setting_and_does_not_call_telegram(saved, missing, message):
    saved[missing] = ""
    rdr = _Reader()

    out = _run(login.send_code(rdr))

    assert message in out["error"]
    assert "Settings" in out["error"]
    assert rdr.calls == []


def test_a_non_numeric_api_id_is_refused_before_telegram_sees_it(saved):
    saved["telegram_api_id"] = "12ab"
    rdr = _Reader()

    out = _run(login.send_code(rdr))

    assert "API ID" in out["error"]
    assert rdr.calls == []


def test_no_reader_on_this_machine_is_an_error_not_a_crash():
    out = _run(login.send_code(None))

    assert "not running" in out["error"]


def test_the_offline_debug_reader_has_no_login_and_says_so(saved):
    class _DebugReader:  # FakeTelegramReader carries no auth methods
        pass

    out = _run(login.send_code(_DebugReader()))

    assert "not running" in out["error"]


def test_the_code_and_password_are_forwarded_trimmed_and_unchanged():
    rdr = _Reader(result={"auth_state": "connected"})

    _run(login.verify_code(rdr, " 12345 "))
    _run(login.verify_2fa(rdr, "pass word"))

    assert rdr.calls == [("verify_code", "12345"), ("verify_2fa", "pass word")]


def test_disconnect_and_reset_report_success():
    rdr = _Reader()

    assert _run(login.disconnect(rdr)) == {"ok": True}
    assert _run(login.reset_session(rdr)) == {"ok": True}
    assert rdr.calls == [("disconnect",), ("reset_session",)]


def test_groups_are_listed_from_the_reader():
    rdr = _Reader(groups=[{"id": -100, "name": "Gold VIP", "type": "channel", "unread_count": 3}])

    assert _run(login.list_groups(rdr)) == [
        {"id": -100, "name": "Gold VIP", "type": "channel", "unread_count": 3}]


def test_groups_with_no_reader_is_an_empty_list():
    assert _run(login.list_groups(None)) == []


def test_assigning_a_group_selects_it_persists_it_then_starts_listening():
    """The order is the point: persisting before the listener starts means a
    restart restores the slot even if starting it failed."""
    rdr = _Reader()

    out = _run(login.assign_group(rdr, slot=2, group_id=-100, group_name="Gold VIP"))

    assert rdr.calls == [
        ("select_group", -100, "Gold VIP", 2),
        ("save_group_selections",),
        ("start_listener", 2),
    ]
    assert out["slot"] == 2
    assert out["group_name"] == "Gold VIP"
    assert out["listener_active"] is True


@pytest.mark.parametrize("slot", [0, 4, -1])
def test_a_slot_outside_the_reader_range_is_refused(slot):
    rdr = _Reader()

    out = _run(login.assign_group(rdr, slot=slot, group_id=-100, group_name="Gold VIP"))

    assert "slot" in out["error"].lower()
    assert rdr.calls == []


# ── The real reader keeps the credentials it logged in with ───────────────────

class _StubClient:
    def __init__(self):
        self.connected = False

    async def connect(self):
        self.connected = True

    async def is_user_authorized(self):
        return False

    async def send_code_request(self, phone):
        class _R:
            phone_code_hash = "hash"
        return _R()

    async def disconnect(self):
        self.connected = False


def test_the_reader_remembers_the_credentials_it_sent_the_code_with(tmp_path, monkeypatch):
    """The reader was built at startup from a config with no API ID. Its
    reconnect and session restore read `_get_api_id()`, so without this a login
    done before a restart would be dropped as 'No session file' on the first
    reconnect."""
    from backend.src.services.telegram import reader as reader_mod
    monkeypatch.setattr(reader_mod.db_module, "save_telegram_reader_event", lambda *a, **k: None)
    rdr = reader_mod.TelegramReader({"sessions_dir": str(tmp_path)})
    monkeypatch.setattr(rdr, "_make_client", lambda api_id, api_hash: _StubClient())

    out = _run(rdr.send_code("+447700900123", api_id_override=123456, api_hash_override="abcdef"))

    assert out["auth_state"] == "awaiting_code"
    assert rdr._get_api_id() == 123456
    assert rdr._get_api_hash() == "abcdef"
