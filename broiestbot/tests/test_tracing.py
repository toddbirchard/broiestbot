"""Test the Datadog tracing which wraps each chat message."""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import tracing
from ddtrace.trace import tracer
from logger import json_formatter

from broiestbot.bot import Bot, name_trace


def test_klipy_key_is_scrubbed_from_traces():
    with tracer.start_span("aiohttp.request") as span:
        span.set_tag("http.url", "https://api.klipy.com/api/v1/secret-key/gifs/search?q=dog")
    with patch("tracing.KLIPY_API_KEY", "secret-key"):
        assert tracing.CredentialFilter().process_trace([span]) == [span]
    assert span.get_tag("http.url") == "https://api.klipy.com/api/v1/[redacted]/gifs/search?q=dog"


def test_tests_never_send_traces():
    assert not tracer.enabled


def test_name_trace_renames_the_root_span():
    with tracer.trace("chat.message", resource="message") as root, tracer.trace("child") as child:
        name_trace("!weather")
        assert root.resource == "!weather"
        assert child.resource == "child"


def test_name_trace_outside_a_trace_does_nothing():
    name_trace("!weather")


def test_on_message_is_traced():
    assert hasattr(Bot.on_message, "__wrapped__")


def _log(record_fields: dict, message: str = "[room] [user] [1.2.3.4]: hi", level: str = "INFO") -> dict:
    record = {
        "time": datetime(2026, 12, 25),
        "level": SimpleNamespace(name=level),
        "message": message,
        "extra": {},
        **record_fields,
    }
    json_formatter(record)
    return json.loads(record["extra"]["serialized"])


def test_json_logs_carry_the_trace_id():
    ids = {"dd.trace_id": "abc123", "dd.span_id": "42"}
    for log in (_log(ids), _log(ids, "Bot failed", "ERROR")):
        assert log["dd.trace_id"] == "abc123" and log["dd.span_id"] == "42"


def test_json_logs_outside_a_trace_have_no_trace_id():
    assert "dd.trace_id" not in _log({"dd.trace_id": "0", "dd.span_id": "0"})
    assert "dd.trace_id" not in _log({})
