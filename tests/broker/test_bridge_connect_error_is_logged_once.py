"""A bridge that cannot connect must say why once, not on every request.

2026-12-10, admin console diagnostics, a Windows client on v0.617 with no MT5
account saved: "No credentials configured" 2,828 times in 55 minutes, about one
a second. `_ensure_connected()` calls `_connect()` from every HTTP request and
the 250 ms tick pump, and `_connect()` logged the same ERROR each time. It
filled the whole 3,000-line diagnostics window, so nothing else that client
logged could be seen.

The status the dashboard reads (`_last_error`) is still set on every attempt;
only the log line is held back. A different error, or the same one after the
interval, is logged again.

Nothing here reaches a broker: the MetaTrader5 module is a stand-in.
"""
from __future__ import annotations

import logging

import pytest

import mt5_bridge
import mt5_terminal

NOW = 1_790_000_000.0


class _NoTerminalMT5:
    """A MetaTrader5 stand-in whose terminal never attaches."""

    def initialize(self, *args, **kwargs):
        return False

    def last_error(self):
        return (-10003, "IPC initialize failed, MetaTrader 5 x64 not found")

    def shutdown(self):
        return None


@pytest.fixture
def no_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(mt5_bridge, "_MT5_AVAILABLE", True)
    monkeypatch.setattr(mt5_bridge, "MT5_LOGIN", 0)
    monkeypatch.setattr(mt5_bridge, "MT5_PASSWORD", "")
    monkeypatch.setattr(mt5_bridge, "CONFIG_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(mt5_bridge, "_connected", False)
    now = [NOW]
    monkeypatch.setattr(mt5_terminal.time, "time", lambda: now[0])
    mt5_terminal.reset_connect_error_log()
    yield now
    mt5_terminal.reset_connect_error_log()


def _errors(caplog, text):
    return [r for r in caplog.records
            if r.levelno >= logging.ERROR and text in r.getMessage()]


def test_repeated_missing_credentials_log_once_then_again_after_the_interval(
        no_credentials, caplog):
    now = no_credentials
    with caplog.at_level(logging.DEBUG, logger="mt5_bridge"):
        for _ in range(50):
            assert mt5_bridge._connect() is False
            assert "No credentials configured" in mt5_bridge._last_error
            now[0] += 1
        assert len(_errors(caplog, "No credentials configured")) == 1

        now[0] += mt5_terminal.CONNECT_ERROR_LOG_EVERY_S
        mt5_bridge._connect()
        assert len(_errors(caplog, "No credentials configured")) == 2


def test_a_different_error_is_logged_straight_away(no_credentials, monkeypatch, caplog):
    with caplog.at_level(logging.DEBUG, logger="mt5_bridge"):
        mt5_bridge._connect()
        mt5_bridge._connect()
        assert len(_errors(caplog, "No credentials configured")) == 1

        # Credentials saved; the terminal is not running. That is news.
        monkeypatch.setattr(mt5_bridge, "MT5_LOGIN", 12345678)
        monkeypatch.setattr(mt5_bridge, "MT5_PASSWORD", "test-password")
        monkeypatch.setattr(mt5_bridge, "mt5", _NoTerminalMT5(), raising=False)
        monkeypatch.setattr(mt5_terminal, "find_terminal_path", lambda *a, **k: "")
        assert mt5_bridge._connect() is False
        terminal_errors = [r for r in caplog.records
                           if r.levelno >= logging.ERROR
                           and "No credentials configured" not in r.getMessage()]
        assert len(terminal_errors) == 1


def test_the_same_error_is_logged_again_after_a_successful_connect(no_credentials, caplog):
    with caplog.at_level(logging.DEBUG, logger="mt5_bridge"):
        mt5_bridge._connect()
        mt5_terminal.reset_connect_error_log()     # what a successful connect does
        mt5_bridge._connect()
        assert len(_errors(caplog, "No credentials configured")) == 2
