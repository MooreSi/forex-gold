"""Report a message the scan loop could not process -- once, not every cycle.

The scan loop re-reads every message still in the reader's fetch window about
once a second. A message whose parse raises is skipped and then retried on the
next cycle, so before this one malformed message wrote a full traceback to the
log every second for as long as it stayed in the window: TestGol's "TP3: .
3755", 2026-12-10, produced one per second until the parser was fixed.

The retry itself is kept -- a learned rule or an edit may make the message
parse on a later cycle. Only the logging is limited: the first failure of a
given message body is an ERROR with its traceback, repeats are DEBUG.

Keyed on the message id AND a digest of its text, for the same reason as the
bare-direction memory in scan_parse_classify: a Telegram edit keeps the id and
changes the text, and an edited message that still fails is news. Bounded and
insertion-ordered, dropping the oldest, because this lives for the whole
process.
"""
from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict

_MEMORY = 512
_reported: "OrderedDict[tuple[str, str, str], None]" = OrderedDict()


def report_scan_failure(log: logging.Logger, msg: dict, exc: BaseException) -> None:
    key = (str(msg.get("group_id")), str(msg.get("id")),
           hashlib.sha1(str(msg.get("text") or "").encode("utf-8")).hexdigest())
    if key in _reported:
        log.debug("Signal scan still failing for tg_id=%s (channel=%s): %s",
                  msg.get("id"), msg.get("group_id"), exc)
        return
    _reported[key] = None
    if len(_reported) > _MEMORY:
        _reported.popitem(last=False)
    log.error("Signal scan failed for tg_id=%s (channel=%s) — skipping this message, "
              "continuing the batch (retried every cycle; repeats are logged at "
              "DEBUG): %s", msg.get("id"), msg.get("group_id"), exc,
              exc_info=(type(exc), exc, exc.__traceback__))
