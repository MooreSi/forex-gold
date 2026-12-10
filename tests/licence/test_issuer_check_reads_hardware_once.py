"""The issuer check must not shell out to the hardware on every call.

`is_licence_issuer_machine()` is asked twice on every header poll (feedback
notices and the unread count, `api/routers/system.py`), and the header is
polled every five seconds. On Windows each fingerprint read runs up to six
`wmic` / PowerShell `Get-CimInstance` subprocesses, synchronously, on the
event loop. The admin console's diagnostics on 2026-12-10 showed 7 of 9
online clients logging LoopMonitor stalls, the worst 16-94 s, with the
blocked stack `_cim_field / _wmic_field < _compute_hash < get_fingerprint <
is_licence_issuer_machine < completed_notices`.

The build is open source and no licence is checked (`edition.py`), so the one
question the fingerprint still answers at run time is "is this the admin
server?" -- decided once at startup, and what keeps every other machine on the
client side, reporting to the console. The hardware is read once per process
and every later ask gets that same answer, so the header poll can never
disagree with the server-or-client choice startup made. An incomplete read is
kept too: re-reading it on a timer would bring the stall back on exactly the
machines (VPSes with a blank board serial) that produce one.
"""
from __future__ import annotations

import pytest

from backend.src.config.licence import fingerprint as fp
from backend.src.config.licence import issuer as issuer_mod

_COLLECTORS = ("_macos_stable_input", "_windows_stable_input",
               "_fallback_stable_input")


@pytest.fixture
def hardware(monkeypatch):
    """Drive every platform's collector from one box and count the reads."""
    box = {"value": "UUID-1|BOARD-1|CPU-1", "reads": 0, "explode": False}

    def _read():
        box["reads"] += 1
        if box["explode"]:
            raise RuntimeError("WMI unavailable")
        return box["value"]

    for name in _COLLECTORS:
        monkeypatch.setattr(fp, name, _read)
    fp._memo.clear()
    yield box
    fp._memo.clear()


class TestTheIssuerCheckIsCheap:
    def test_repeated_issuer_checks_read_the_hardware_once(self, hardware):
        for _ in range(5):
            issuer_mod.is_licence_issuer_machine()
        assert hardware["reads"] == 1

    def test_the_memo_gives_the_same_answer_as_a_fresh_read(self, hardware):
        assert fp.machine_fingerprint() == fp.get_fingerprint()

    def test_the_issuer_machine_is_still_recognised(self, hardware, monkeypatch):
        monkeypatch.setenv("FOREX_ADMIN_MACHINE_FINGERPRINT", fp.get_fingerprint())
        assert issuer_mod.is_licence_issuer_machine() is True
        assert issuer_mod.is_licence_issuer_machine() is True

    def test_a_client_stays_a_client_on_every_ask(self, hardware, monkeypatch):
        """The direction that keeps a machine reporting to the console."""
        monkeypatch.setenv("FOREX_ADMIN_MACHINE_FINGERPRINT",
                           "FOREX-00000000-00000000-00000000-00000000")
        assert [issuer_mod.is_licence_issuer_machine() for _ in range(3)] == [False] * 3


class TestAnIncompleteReadIsNotRetried:
    def test_an_empty_field_is_kept_rather_than_read_again(self, hardware):
        hardware["value"] = "UUID-1||CPU-1"
        first = fp.machine_fingerprint()
        hardware["value"] = "UUID-1|BOARD-1|CPU-1"
        assert fp.machine_fingerprint() == first
        assert hardware["reads"] == 1

    def test_a_collector_that_explodes_still_yields_a_fingerprint_once(
            self, hardware):
        hardware["explode"] = True
        first = fp.machine_fingerprint()
        assert first.startswith("FOREX-")
        assert fp.machine_fingerprint() == first
        assert hardware["reads"] == 1

    def test_get_fingerprint_itself_still_reads_fresh(self, hardware):
        """Only the memo is cached. A caller that asks for a fresh read
        (registration, a pushed licence) still gets one."""
        fp.get_fingerprint()
        fp.get_fingerprint()
        assert hardware["reads"] == 2
