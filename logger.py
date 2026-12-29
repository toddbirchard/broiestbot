"""Custom logger and error notifications."""

import json
import re
import traceback
from datetime import datetime
from queue import Full, Queue
from sys import stdout
from threading import Thread
from time import monotonic
from typing import TYPE_CHECKING, Optional

from loguru import logger

from config import (
    BASE_DIR,
    ENVIRONMENT,
    KLIPY_API_KEY,
    SMS_ALERT_COOLDOWN,
    SMS_ALERT_QUEUE_SIZE,
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_BRO_PHONE_NUMBER,
    TWILIO_SENDER_PHONE,
)

if TYPE_CHECKING:
    from loguru import Logger

CHAT_LOG_PATTERN = re.compile(
    r"^\[(?P<room>[^]]*)] \[(?P<user>[^]]*)](?: \[(?P<ip>[^]]*)])?: (?P<body>.*)",
    re.DOTALL,
)

# `bot.py` logs this placeholder in rooms where the bot isn't a mod (Chatango only discloses IPs to mods).
MISSING_IP_PLACEHOLDER = "no IP address"


def json_formatter(record: dict) -> str:
    """
    Serialize a log record as a single JSON object.

    :param dict record: Log object containing log metadata & message.

    :returns: str
    """
    if isinstance(record, (str, bool)):
        return json.dumps(construct_json_from_corrupted_log(record))

    log = {
        "time": record["time"].strftime("%m/%d/%Y, %H:%M:%S"),
        "level": record["level"].name,
        "message": record.get("message") or "(No message provided)",
    }
    # `ddtrace` adds these to every record. The trace ID is "0" for a log written outside any trace.
    if record.get("dd.trace_id", "0") != "0":
        log["trace"] = {key: record[key] for key in ("dd.trace_id", "dd.span_id")}
    # Datadog reads these standard attributes as the error's type & stack trace.
    if record["extra"].get("traceback"):
        log["exception"] = {
            "error.kind": record["exception"].type.__name__,
            "error.stack": record["extra"]["traceback"],
        }
    if log["level"] in ("ERROR", "CRITICAL"):
        serialized = serialize_error(log)
    else:
        serialized = serialize_chat_message(log)
    record["extra"]["serialized"] = serialized
    return "{extra[serialized]}\n"


def serialize_chat_message(log: dict) -> str:
    """
    Construct JSON log record for a message logged from within a Chatango room.

    Falls back to a plain record when the log isn't a chat message (bot lifecycle
    events, moderation checks, etc.); such logs are still valid JSON.

    :param dict log: Dictionary containing logged message with metadata.

    :returns: str
    """
    try:
        chat_data = CHAT_LOG_PATTERN.match(log["message"])
        if chat_data is None:
            return serialize_default(log)
        subset = {
            "time": log["time"],
            "message": chat_data["body"].replace("\n", "\t"),
            "level": log["level"],
            "room": chat_data["room"],
            "user": chat_data["user"],
            **log.get("trace", {}),
            **log.get("exception", {}),
        }
        if chat_data["ip"] and chat_data["ip"] != MISSING_IP_PLACEHOLDER:
            subset["ip"] = chat_data["ip"]
        return json.dumps(subset)
    except Exception as e:
        return serialize_default(log, error=f"Logging error occurred: {str(e)}")


def serialize_error(log: dict) -> str:
    """
    Construct error log record.

    :param dict log: Dictionary containing logged message with metadata.

    :returns: str
    """
    return serialize_default(log)


def serialize_default(log: dict, error: Optional[str] = None) -> str:
    """
    Construct a bare log record out of a message which has no additional metadata.

    :param dict log: Dictionary containing logged message with metadata.
    :param str error: Optional error encountered while serializing the log.

    :returns: str
    """
    subset = {
        "time": log["time"],
        "level": log["level"],
        "message": log["message"],
        **log.get("trace", {}),
        **log.get("exception", {}),
    }
    if error:
        subset["error"] = error
    return json.dumps(subset)


def construct_json_from_corrupted_log(log: str) -> dict:
    """
    Create JSON log record from corrupt string.

    :param str log: Corrupt log string.

    :returns: str
    """
    return {
        "time": datetime.strftime(datetime.now(), "%m/%d/%Y, %H:%M:%S"),
        "level": "ERROR",
        "message": log,
    }


def _redact_text(text: str) -> str:
    """
    Strip credentials out of text bound for the logs.

    :param str text: Log message or traceback.

    :returns: str
    """
    if KLIPY_API_KEY:
        text = text.replace(KLIPY_API_KEY, "[redacted]")
    if "?" in text:
        text = re.sub(
            r"(?i)([?&](?:api_?key|access_key|access_token|client_secret|token)=)[^&\s'\"]+", r"\1[redacted]", text
        )
    return text


def _redact(record: dict) -> None:
    """
    Sanitize credentials before any log sink sees the record.

    The traceback is rendered here rather than with Loguru's `{exception}`: an exception's own text can
    quote a URL carrying an API key, and `{exception}` would write it out unredacted. The standard
    library's rendering also leaves out variable values, which Loguru's includes by default.
    """
    record["message"] = _redact_text(record["message"])
    exception = record["exception"]
    if exception is not None and exception.type is not None:
        record["extra"]["traceback"] = _redact_text("".join(traceback.format_exception(*exception)))


def _alert_sink():
    """Keep Twilio off the caller thread. Only send the error location, never request data."""
    from twilio.http.http_client import TwilioHttpClient
    from twilio.rest import Client

    pending = Queue(maxsize=SMS_ALERT_QUEUE_SIZE)
    sms = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, http_client=TwilioHttpClient(timeout=5))

    def deliver():
        while True:
            body = pending.get()
            try:
                sms.messages.create(body=body, from_=TWILIO_SENDER_PHONE, to=TWILIO_BRO_PHONE_NUMBER)
            except Exception as exc:
                logger.warning(f"SMS alert failed ({type(exc).__name__})")
            finally:
                pending.task_done()

    Thread(target=deliver, daemon=True, name="sms-alerts").start()
    # Loguru serializes calls to each sink. Each call site gets its own cooldown.
    last_sent = {}

    def enqueue(message):
        record = message.record
        source = f"{record['name']}.{record['function']}:{record['line']}"
        now = monotonic()
        if source in last_sent and now - last_sent[source] < SMS_ALERT_COOLDOWN:
            return
        try:
            pending.put_nowait(f"BROBOT {record['level'].name} at {source} ({record['time']:%H:%M:%S})")
        except Full:
            return
        last_sent[source] = now

    return enqueue


def log_formatter(record: dict) -> str:
    """
    Formatter for .log records

    :param dict record: Key/value object containing log message & metadata.

    :returns: str
    """
    trace = "{extra[traceback]}" if record["extra"].get("traceback") else ""
    if record["level"].name == "TRACE":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #d2eaff>{level}</fg #d2eaff>: <light-white>{message}</light-white>\n"
            + trace
        )
    if record["level"].name == "INFO":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #98bedf>{level}</fg #98bedf>: <light-white>{message}</light-white>\n"
            + trace
        )
    if record["level"].name == "WARNING":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> |  <fg #b09057>{level}</fg #b09057>: <light-white>{message}</light-white>\n"
            + trace
        )
    if record["level"].name == "SUCCESS":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #6dac77>{level}</fg #6dac77>: <light-white>{message}</light-white>\n"
            + trace
        )
    if record["level"].name == "ERROR":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #a35252>{level}</fg #a35252>: <light-white>{message}</light-white>\n"
            + trace
        )
    if record["level"].name == "CRITICAL":
        return (
            "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #521010>{level}</fg #521010>: <light-white>{message}</light-white>\n"
            + trace
        )
    return (
        "<fg #5278a3>{time:MM-DD-YYYY HH:mm:ss}</fg #5278a3> | <fg #98bedf>{level}</fg #98bedf>: <light-white>{message}</light-white>\n"
        + trace
    )


def create_logger():
    """Configure custom logger."""
    logger.remove()
    logger.configure(patcher=_redact)
    logger.add(stdout, colorize=True, catch=True, format=log_formatter, level="TRACE")
    if ENVIRONMENT == "production":
        if all((TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_SENDER_PHONE, TWILIO_BRO_PHONE_NUMBER)):
            logger.add(_alert_sink(), level="ERROR", format="{message}", diagnose=False)
        # Human-readable info logs
        logger.add(
            "/var/log/broiestbot/info.log",
            colorize=True,
            catch=True,
            level="TRACE",
            format=log_formatter,
            rotation="5 MB",
            compression="zip",
        )
        # Human-readable error logs
        logger.add(
            "/var/log/broiestbot/error.log",
            colorize=True,
            catch=True,
            level="ERROR",
            format=log_formatter,
            rotation="5 MB",
            compression="zip",
        )
        # Datadog JSON logs
        logger.add(
            "/var/log/broiestbot/info.json",
            format=json_formatter,
            rotation="5 MB",
            compression="zip",
            level="TRACE",
        )
    elif ENVIRONMENT == "development":
        # Human-readable info logs
        logger.add(
            f"{BASE_DIR}/logs/info.log",
            colorize=True,
            catch=True,
            level="TRACE",
            format=log_formatter,
            rotation="5 MB",
            compression="zip",
        )
        # Human-readable error logs
        logger.add(
            f"{BASE_DIR}/logs/error.log",
            colorize=True,
            catch=True,
            level="ERROR",
            format=log_formatter,
            rotation="5 MB",
            compression="zip",
        )
        # Datadog JSON logs
        logger.add(
            f"{BASE_DIR}/logs/info.json",
            format=json_formatter,
            rotation="5 MB",
            compression="zip",
            level="TRACE",
        )
    return logger


LOGGER: "Logger" = create_logger()
