"""Test persisting & serialization of logs."""

import json
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from logger import LOGGER, _alert_sink, json_formatter, log_formatter


def test_json_line_redacts_credentials(tmp_path):
    target = tmp_path / "log.json"
    handler = LOGGER.add(target, format=json_formatter)
    try:
        with patch("logger.KLIPY_API_KEY", "secret-key"):
            LOGGER.error("https://example.test/secret-key/path?token=private")
    finally:
        LOGGER.remove(handler)
    message = json.loads(target.read_text())["message"]
    assert "secret-key" not in message and "private" not in message


def _log_failure(target, formatter) -> str:
    """Log a caught exception whose text and local variables both hold a credential."""

    def fail():
        password = "hunter2"  # noqa: F841 -- must not be written out with the traceback
        raise ValueError("https://example.test/secret-key/path?token=private {not_a_field} <red>")

    handler = LOGGER.add(target, format=formatter)
    try:
        with patch("logger.KLIPY_API_KEY", "secret-key"):
            try:
                fail()
            except ValueError as e:
                LOGGER.exception(f"Unexpected error: {e}")
    finally:
        LOGGER.remove(handler)
    return target.read_text()


@pytest.mark.parametrize("formatter", [log_formatter, json_formatter])
def test_exceptions_are_logged_with_a_redacted_traceback(tmp_path, formatter):
    output = _log_failure(tmp_path / "log", formatter)

    assert "Traceback (most recent call last)" in output
    assert "test_logger.py" in output and "in fail" in output
    assert "{not_a_field} <red>" in output
    for secret in ("secret-key", "token=private", "hunter2"):
        assert secret not in output


def test_json_traceback_uses_datadog_error_fields(tmp_path):
    lines = _log_failure(tmp_path / "log.json", json_formatter).splitlines()

    assert len(lines) == 1, "a traceback must not split the JSON record over several lines"
    log = json.loads(lines[0])
    assert log["error.kind"] == "ValueError"
    assert log["error.stack"].startswith("Traceback")
    assert log["message"].startswith("Unexpected error:")


@pytest.mark.parametrize("formatter", [log_formatter, json_formatter])
def test_logs_without_an_exception_have_no_traceback(tmp_path, formatter):
    target = tmp_path / "log"
    handler = LOGGER.add(target, format=formatter)
    try:
        LOGGER.error("plain error")
        LOGGER.exception("nothing was raised")
    finally:
        LOGGER.remove(handler)
    output = target.read_text()
    assert len(output.splitlines()) == 2
    assert "error.stack" not in output and "NoneType" not in output


def test_alert_delivery_is_nonblocking_and_deduplicated():
    entered, release, done = Event(), Event(), Event()

    def send(**kwargs):
        entered.set()
        release.wait(2)
        done.set()

    with patch("twilio.rest.Client") as client:
        create = client.return_value.messages.create
        create.side_effect = send
        handler = LOGGER.add(_alert_sink(), level="ERROR")
        try:
            for _ in range(2):
                LOGGER.error("sensitive payload")
            assert entered.wait(1) and not done.is_set()
        finally:
            release.set()
            LOGGER.remove(handler)
        assert done.wait(1)
        create.assert_called_once()
        assert "sensitive" not in create.call_args.kwargs["body"]


@pytest.fixture
def log_record_factory():
    """Build a minimal Loguru-style record for a given level & message."""

    def _factory(level: str, message: str) -> dict:
        return {
            "time": datetime(2026, 8, 21, 9, 30, 0),
            "elapsed": timedelta(seconds=3),
            "level": SimpleNamespace(name=level),
            "message": message,
            "extra": {},
        }

    return _factory


@pytest.mark.parametrize(
    "level,message",
    [
        ("INFO", "Starting in dev mode..."),
        ("INFO", "Checking for Daddy anons: username=broiestbro ip=1.2.3.4"),
        ("INFO", "[room] [user] [1.2.3.4]: !weather nyc"),
        ("INFO", "[room] [user] [1.2.3.4] no colon separator"),
        ("INFO", "[room] [user] [no IP address]: hello"),
        ("SUCCESS", "Joined Chatango room 420blazeitxd."),
        ("SUCCESS", "[room] [user]: Successfully connected to room"),
        ("WARNING", "[room] [user]: user was muted"),
        ("TRACE", "raw trace line"),
        ("DEBUG", "raw debug line"),
    ],
)
def test_json_formatter_always_emits_json(log_record_factory, level: str, message: str):
    """Every log level serializes to valid JSON rather than a bare `None`."""
    record = log_record_factory(level, message)
    assert json_formatter(record) == "{extra[serialized]}\n"
    log = json.loads(record["extra"]["serialized"])
    assert log["level"] == level
    assert log["time"] == "08/21/2026, 09:30:00"
    assert log["message"]


def test_json_formatter_parses_chat_metadata(log_record_factory):
    """Chat messages are split into room/user/ip fields, newlines flattened."""
    record = log_record_factory("INFO", "[420blazeitxd] [broiestbro] [1.2.3.4]: multi\nline: message")
    json_formatter(record)
    log = json.loads(record["extra"]["serialized"])
    assert log["room"] == "420blazeitxd"
    assert log["user"] == "broiestbro"
    assert log["ip"] == "1.2.3.4"
    assert log["message"] == "multi\tline: message"


@pytest.mark.parametrize(
    "message",
    [
        "[420blazeitxd] [broiestbro]: hello",
        "[420blazeitxd] [broiestbro] [no IP address]: hello",
    ],
)
def test_json_formatter_omits_ip_when_bot_is_not_moderator(log_record_factory, message: str):
    """Chatango only discloses IPs to mods; room & user are still parsed without one."""
    record = log_record_factory("INFO", message)
    json_formatter(record)
    log = json.loads(record["extra"]["serialized"])
    assert log["room"] == "420blazeitxd"
    assert log["user"] == "broiestbro"
    assert log["message"] == "hello"
    assert "ip" not in log


def test_json_formatter_handles_empty_message(log_record_factory):
    """An empty error message still produces a parseable record."""
    record = log_record_factory("ERROR", "")
    json_formatter(record)
    log = json.loads(record["extra"]["serialized"])
    assert log["level"] == "ERROR"
    assert log["message"] == "(No message provided)"


def test_json_formatter_leaves_record_unmutated(log_record_factory):
    """The record is shared across sinks, so the JSON sink must not rewrite its fields."""
    record = log_record_factory("INFO", "Starting in dev mode...")
    json_formatter(record)
    assert isinstance(record["time"], datetime)
    assert isinstance(record["elapsed"], timedelta)
