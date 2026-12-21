"""A Redis-backed second tier for in-process caches, so a restart doesn't re-spend API quota.

Each caller keeps its own in-process cache as the first tier and consults this one on a miss.
Values are stored as JSON under `cache:<key>` with a TTL, so they need to be JSON-friendly: a dict
keyed by ints comes back keyed by strings, and the caller converts it. Every failure reads as a
miss, and a write that fails is simply skipped.
"""

import json
from typing import Any, Optional, Tuple

from logger import LOGGER
from redis_client import get_async_redis, mark_redis_failure

from config import REDIS_CACHE_MAX_VALUE_BYTES

CACHE_PREFIX = "cache:"


async def cache_get(key: str) -> Optional[Tuple[Any, int]]:
    """
    Fetch a cached value and the seconds it has left to live.

    :param str key: Cache key, without the `cache:` prefix.

    :returns: Optional[Tuple[Any, int]] — None on a miss, an outage or an unreadable entry.
    """
    redis = get_async_redis()
    if redis is None:
        return None
    try:
        async with redis.pipeline(transaction=False) as pipe:
            pipe.get(CACHE_PREFIX + key)
            pipe.ttl(CACHE_PREFIX + key)
            raw, ttl = await pipe.execute()
    except Exception as e:
        mark_redis_failure(e, f"reading cache `{key}`")
        return None
    if raw is None or ttl is None or ttl <= 0:
        return None
    try:
        return json.loads(raw), int(ttl)
    except ValueError:
        LOGGER.warning(f"Discarding unreadable cache entry `{key}`")
        return None


async def cache_set(key: str, value: Any, ttl: int) -> None:
    """
    Store a value for `ttl` seconds, unless it's too large for the shared tier.

    :param str key: Cache key, without the `cache:` prefix.
    :param Any value: JSON-serializable value.
    :param int ttl: Seconds the entry lives.

    :returns: None
    """
    redis = get_async_redis()
    if redis is None or ttl <= 0:
        return
    try:
        raw = json.dumps(value, separators=(",", ":"))
    except (TypeError, ValueError) as e:
        LOGGER.warning(f"Not caching `{key}` in Redis, as it isn't JSON-serializable: {e}")
        return
    if len(raw.encode()) > REDIS_CACHE_MAX_VALUE_BYTES:
        LOGGER.info(f"Not caching `{key}` in Redis: {len(raw)} bytes is over the size cap")
        return
    try:
        await redis.set(CACHE_PREFIX + key, raw, ex=int(ttl))
    except Exception as e:
        mark_redis_failure(e, f"writing cache `{key}`")
