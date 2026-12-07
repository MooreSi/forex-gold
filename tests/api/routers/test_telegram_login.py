"""The Parsing tab's Telegram login and channel picker (bugs/074).

Each endpoint forwards to one controller call with the live reader. A refusal
from the reader (`{"error": ...}`) reaches the browser as a 409 whose message
is the reader's own words, because that is what tells the user what to fix
("Incorrect login code", "Save your phone number ... first").
"""
from __future__ import annotations

import pytest

from backend.src.api.routers import telegram_login as login_router

READER = object()


@pytest.fixture
def ctl(monkeypatch):
    calls: list[tuple] = []
    answers: dict = {}

    def _async(name):
        async def _fn(*args):
            calls.append((name, *args))
            return answers.get(name, {"ok": True})
        return _fn

    for name in ("send_code", "verify_code", "verify_2fa", "disconnect",
                 "reset_session", "list_groups", "assign_group"):
        monkeypatch.setattr(login_router.login_ctl, name, _async(name))
    return {"calls": calls, "answers": answers}


def _client(make_client, reader=READER):
    return make_client(reader_provider=lambda: reader)


def test_send_code_forwards_the_live_reader(make_client, ctl):
    ctl["answers"]["send_code"] = {"auth_state": "awaiting_code", "message": "Login code sent"}

    r = _client(make_client).post("/api/parsing/reader/send-code")

    assert r.status_code == 200
    assert r.json()["auth_state"] == "awaiting_code"
    assert ctl["calls"] == [("send_code", READER)]


def test_a_refusal_from_the_reader_is_a_409_carrying_its_message(make_client, ctl):
    ctl["answers"]["verify_code"] = {"error": "Incorrect login code"}

    r = _client(make_client).post("/api/parsing/reader/verify-code", json={"code": "11111"})

    assert r.status_code == 409
    assert r.json()["error"]["message"] == "Incorrect login code"


def test_the_code_is_passed_through(make_client, ctl):
    _client(make_client).post("/api/parsing/reader/verify-code", json={"code": "24680"})

    assert ctl["calls"] == [("verify_code", READER, "24680")]


def test_the_2fa_password_is_passed_through(make_client, ctl):
    _client(make_client).post("/api/parsing/reader/verify-2fa", json={"password": "s3cret"})

    assert ctl["calls"] == [("verify_2fa", READER, "s3cret")]


def test_disconnect_and_reset_each_reach_their_own_operation(make_client, ctl):
    c = _client(make_client)

    assert c.post("/api/parsing/reader/disconnect").status_code == 200
    assert c.post("/api/parsing/reader/reset-session").status_code == 200
    assert [x[0] for x in ctl["calls"]] == ["disconnect", "reset_session"]


def test_groups_are_listed(make_client, ctl):
    ctl["answers"]["list_groups"] = [{"id": -100, "name": "Gold VIP", "type": "channel", "unread_count": 0}]

    body = _client(make_client).get("/api/parsing/reader/groups").json()

    assert body == {"groups": [{"id": -100, "name": "Gold VIP", "type": "channel", "unread_count": 0}]}


def test_assign_forwards_slot_group_and_name(make_client, ctl):
    ctl["answers"]["assign_group"] = {"slot": 2, "group_name": "Gold VIP", "listener_active": True}

    r = _client(make_client).post("/api/parsing/reader/assign",
                                  json={"slot": 2, "group_id": -100, "group_name": "Gold VIP"})

    assert r.status_code == 200
    assert ctl["calls"] == [("assign_group", READER, 2, -100, "Gold VIP")]


def test_a_node_with_no_reader_still_reaches_the_controller_which_answers_for_it(make_client, ctl):
    """`None` is a state, not a crash: the service says 'not running'."""
    _client(make_client, reader=None).post("/api/parsing/reader/send-code")

    assert ctl["calls"] == [("send_code", None)]


def test_nothing_here_posts_a_message_to_telegram():
    """Login sends a code request; it never posts to a chat. The one outbound
    message call in the layer stays off the Parsing routers."""
    import inspect
    assert "send_message" not in inspect.getsource(login_router)
