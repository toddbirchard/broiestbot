"""Shared async Redis client, plus a circuit breaker so a Redis outage never slows chat down.

`clients.r` stays the synchronous client for handlers running inside `asyncio.to_thread`. Code on
the event loop uses `get_async_redis()` instead. Every caller treats Redis as optional: a missing
config, an outage or a timeout degrades the feature rather than the bot.
"""

import time
from typing import Optional

from logger import LOGGER
from redis.asyncio import Redis

from config import (
    REDIS_DB,
    REDIS_FAILURE_COOLDOWN,
    REDIS_HOST,
    REDIS_PASSWORD,
    REDIS_PORT,
    REDIS_SOCKET_TIMEOUT,
    REDIS_USERNAME,
)

_client: Optional[Redis] = None
# `time.monotonic()` before which Redis is skipped, set after any failed call.
_paused_until = 0.0


def get_async_redis() -> Optional[Redis]:
    """
    Return the process-wide async Redis client, or None while Redis is unconfigured or paused.

    Built lazily: a `redis.asyncio` connection belongs to the event loop which opened it, so the
    client must not be created at import time.

    :returns: Optional[Redis]
    """
    global _client
    if time.monotonic() < _paused_until:
        return None
    if _client is None and REDIS_HOST:
        _client = Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            username=REDIS_USERNAME or None,
            password=REDIS_PASSWORD,
            db=REDIS_DB,
            decode_responses=True,
            socket_timeout=REDIS_SOCKET_TIMEOUT,
            socket_connect_timeout=REDIS_SOCKET_TIMEOUT,
            health_check_interval=30,
        )
    return _client


def mark_redis_failure(error: BaseException, action: str) -> None:
    """
    Log a failed Redis call and skip Redis for `REDIS_FAILURE_COOLDOWN` seconds.

    :param BaseException error: Exception raised by the call.
    :param str action: What was being attempted, for the log line.

    :returns: None
    """
    global _paused_until
    already_paused = time.monotonic() < _paused_until
    _paused_until = time.monotonic() + REDIS_FAILURE_COOLDOWN
    if not already_paused:
        LOGGER.warning(f"Redis failed while {action}; skipping Redis for {REDIS_FAILURE_COOLDOWN}s: {error!r}")


def reset_redis_failures() -> None:
    """Clear the circuit breaker (used by tests)."""
    global _paused_until
    _paused_until = 0.0


async def close_async_redis() -> None:
    """
    Close the async Redis client; called when the bot shuts down.

    :returns: None
    """
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception as e:
            LOGGER.warning(f"Failed to close Redis client: {e!r}")
    _client = None
