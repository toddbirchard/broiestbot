"""Background Redis upkeep: a heartbeat write and flushing buffered usage counts.

The heartbeat guarantees the instance sees traffic every few minutes even on a quiet day, and
gives an outside observer a timestamp of the bot's last sign of life.
"""

import asyncio
from datetime import datetime, timezone

from logger import LOGGER
from redis_client import get_async_redis, mark_redis_failure

from config import REDIS_HEARTBEAT_KEY, REDIS_MAINTENANCE_INTERVAL

from .usage import flush_http_usage


async def redis_maintenance_tick() -> None:
    """
    Write the heartbeat and flush HTTP usage counts, logging rather than raising failures.

    :returns: None
    """
    redis = get_async_redis()
    if redis is None:
        return
    try:
        await redis.set(
            REDIS_HEARTBEAT_KEY,
            datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
            ex=REDIS_MAINTENANCE_INTERVAL * 3,
        )
    except Exception as e:
        mark_redis_failure(e, "writing the heartbeat")
        return
    await flush_http_usage()


async def run_redis_maintenance() -> None:
    """
    Run `redis_maintenance_tick` every `REDIS_MAINTENANCE_INTERVAL` seconds until cancelled.

    :returns: None
    """
    while True:
        try:
            await redis_maintenance_tick()
        except Exception as e:  # Never let the loop die: it's the only thing keeping Redis warm.
            LOGGER.exception(f"Redis maintenance tick failed: {e}")
        await asyncio.sleep(REDIS_MAINTENANCE_INTERVAL)
