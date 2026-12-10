"""One TLS client context for outbound HTTPS, built once.

`httpx.AsyncClient()` with the default `verify=True` loads certifi's CA bundle
into a new `ssl.SSLContext` each time it is constructed -- up to 0.8 s on the
event loop per Telegram alert on client machines (admin console diagnostics,
2026-12-10). A context is safe to share between clients and threads once
built, so it is built once and passed as `verify=`.

`shared_ssl_context_async()` builds it on a worker thread the first time, so
even that first build is off the loop. Verification is unchanged: this is
exactly the context httpx would have built itself.
"""
from __future__ import annotations

import asyncio
import ssl

import httpx

_memo: dict = {}


def shared_ssl_context() -> ssl.SSLContext:
    if "ctx" not in _memo:
        _memo["ctx"] = httpx.create_ssl_context()
    return _memo["ctx"]


async def shared_ssl_context_async() -> ssl.SSLContext:
    ctx = _memo.get("ctx")
    return ctx if ctx is not None else await asyncio.to_thread(shared_ssl_context)
