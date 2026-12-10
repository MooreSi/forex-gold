"""A Telegram alert must not build a TLS context on the event loop.

`httpx.AsyncClient()` with the default `verify=True` loads certifi's CA bundle
into a fresh `ssl.SSLContext` every time it is constructed, and
`send_message` constructs one per alert. Admin console diagnostics,
2026-12-10: stalls up to 0.8 s in `ssl.create_default_context <
create_ssl_context < AsyncClient.__init__ < alerts.send_message <
signal_broadcast.publish`.

The context is now built once, on a worker thread, and handed to every
client as `verify=`.
"""
from __future__ import annotations

import ssl
import threading

import pytest

from backend.src.services.telegram import alerts
from backend.src.utils import tls_context


class _Response:
    status_code = 200
    text = ""


class _Client:
    def __init__(self, seen, **kw):
        seen.append(kw)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None):
        return _Response()


@pytest.fixture
def wire(monkeypatch):
    seen: list = []
    monkeypatch.setattr(alerts.db_module, "get_telegram_config",
                        lambda: {"enabled": 1, "bot_token_enc": "t", "chat_id": "c"})
    monkeypatch.setattr(alerts.db_module, "log_telegram_event", lambda *a: None)
    monkeypatch.setattr(alerts, "_is_debug", lambda: False)
    monkeypatch.setattr(alerts.httpx, "AsyncClient", lambda **kw: _Client(seen, **kw))
    return seen


@pytest.fixture
def builds(monkeypatch):
    calls: list = []
    real = tls_context.httpx.create_ssl_context

    def _counting(*a, **kw):
        calls.append(threading.get_ident())
        return real(*a, **kw)

    monkeypatch.setattr(tls_context.httpx, "create_ssl_context", _counting)
    tls_context._memo.clear()
    yield calls
    tls_context._memo.clear()


@pytest.mark.asyncio
async def test_alerts_share_one_context_built_off_the_loop(wire, builds):
    assert await alerts.send_message("one", event_type="t1")
    assert await alerts.send_message("two", event_type="t2")

    assert len(builds) == 1, "the TLS context was rebuilt per alert"
    assert builds[0] != threading.get_ident(), "built on the event loop"
    contexts = [kw.get("verify") for kw in wire]
    assert all(isinstance(c, ssl.SSLContext) for c in contexts)
    assert contexts[0] is contexts[1]


def test_the_shared_context_still_verifies_certificates(builds):
    ctx = tls_context.shared_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
