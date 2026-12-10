"""The remote client's status heartbeat is built off the event loop.

`_build_status()` runs `git rev-parse` (`get_commit_report`) and, on the HTTP
bridge, a blocking `urlopen(.../health)`. It used to be called inline in
`_connect_loop`, so both ran on the event loop once a minute. Admin console
diagnostics, 2026-12-10: stalls up to 1.9 s blocked in
`core_app_update.get_commit_report < _commit_report < _build_status <
_connect_loop`, and others in `socket.create_connection < _build_status`.

The heartbeat must still reach the console: that is how every machine shows
as online with its commit.
"""
from __future__ import annotations

import threading

import pytest

from backend.src.services.cluster.remote import client as rc
from backend.src.services.cluster.remote.protocol import MSG_WELCOME
from tests.remote.test_client_connect_loop import (  # noqa: F401 -- fixtures
    _one_connection, _run, _Ws, env, restarts, token_file,
)

pytestmark = pytest.mark.asyncio


async def test_the_status_is_built_on_a_worker_thread_and_still_sent(
        env, restarts, monkeypatch):
    built_on: list = []

    def _build_status(positions):
        built_on.append(threading.get_ident())
        return {"type": "status", "trades_open": positions}

    async def _positions():
        return 2

    monkeypatch.setattr(rc, "_build_status", _build_status)
    monkeypatch.setattr(rc._broker_positions, "broker_position_count", _positions)
    ws = _Ws([{"type": MSG_WELCOME}, {"type": "noop"}])
    _one_connection(monkeypatch, ws)

    await _run()

    assert built_on, "no status was built"
    assert built_on[0] != threading.get_ident(), \
        "the heartbeat was built on the event loop's thread"
    assert {"type": "status", "trades_open": 2} in ws.sent
