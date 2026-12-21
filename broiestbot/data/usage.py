"""Daily counts of outbound HTTP requests per host, kept in Redis for `!apiusage`.

Every request made through the shared `aiohttp` session is counted by a trace hook in
`http_client.py`. Counting is in-process and synchronous, so it costs a request nothing; the
counts are flushed to Redis by the maintenance loop (and before `!apiusage` reads them). Days are
UTC, matching when API-Sports & RapidAPI reset their daily quotas.
"""

from collections import Counter
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from redis_client import get_async_redis, mark_redis_failure

from config import HTTP_USAGE_RETENTION_DAYS

USAGE_KEY_PREFIX = "usage:http:"

#: `(UTC date, host)` -> requests not yet flushed to Redis.
_unflushed: Counter[Tuple[str, str]] = Counter()


def usage_day(now: Optional[datetime] = None) -> str:
    """
    The UTC date a request made at `now` is counted against.

    :param Optional[datetime] now: Defaults to the current time.

    :returns: str
    """
    return (now or datetime.now(tz=timezone.utc)).astimezone(timezone.utc).date().isoformat()


def count_http_request(host: Optional[str]) -> None:
    """
    Count one outbound request to `host` against today.

    :param Optional[str] host: Host the request was made to.

    :returns: None
    """
    if host:
        _unflushed[(usage_day(), host.lower())] += 1


async def flush_http_usage() -> bool:
    """
    Add every buffered count to its day's Redis hash, putting them back if the write fails.

    :returns: bool — whether everything buffered is now in Redis.
    """
    if not _unflushed:
        return True
    redis = get_async_redis()
    if redis is None:
        return False
    pending = dict(_unflushed)
    _unflushed.clear()
    ttl = HTTP_USAGE_RETENTION_DAYS * 24 * 60 * 60
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for (day, host), count in pending.items():
                pipe.hincrby(USAGE_KEY_PREFIX + day, host, count)
            for day in {day for day, _ in pending}:
                pipe.expire(USAGE_KEY_PREFIX + day, ttl)
            await pipe.execute()
    except Exception as e:
        _unflushed.update(pending)
        mark_redis_failure(e, "flushing HTTP usage counts")
        return False
    return True


async def http_usage(day: str) -> Optional[Dict[str, int]]:
    """
    Requests made to each host on a UTC day, including any not yet flushed.

    :param str day: UTC date, as `usage_day` formats it.

    :returns: Optional[Dict[str, int]] — None when Redis can't be read.
    """
    await flush_http_usage()
    redis = get_async_redis()
    if redis is None:
        return None
    try:
        stored = await redis.hgetall(USAGE_KEY_PREFIX + day)
    except Exception as e:
        mark_redis_failure(e, "reading HTTP usage counts")
        return None
    counts = Counter({host: int(count) for host, count in stored.items()})
    counts.update({host: count for (count_day, host), count in _unflushed.items() if count_day == day})
    return dict(counts)
