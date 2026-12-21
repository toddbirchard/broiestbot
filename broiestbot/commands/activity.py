"""`!seen <user>` & `!yappers [week]`, answered from the activity `broiestbot/data/activity.py` records."""

import time
from collections import Counter
from html import escape
from typing import Optional

from emoji import emojize
from redis_client import get_async_redis, mark_redis_failure

from broiestbot.data.activity import activity_day, seen_key, yappers_key
from config import SEEN_TTL, YAPPERS_LIMIT, YAPPERS_WEEK_DAYS

REDIS_UNAVAILABLE_RESPONSE = emojize(":warning: my memory is offline rn, try again later :warning:", language="en")


def format_elapsed(seconds: float) -> str:
    """
    Render a span of time as its two largest units, e.g. `3h 12m` or `2d 4h`.

    :param float seconds: Seconds elapsed; anything under a minute reads as `<1m`.

    :returns: str
    """
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "<1m"
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts[:2])


async def seen_user(room_name: str, user_name: str, args: Optional[str]) -> str:
    """
    When someone last spoke in this room, and what they said (`!seen <user>`).

    :param str room_name: Room the command was sent from.
    :param str user_name: User who triggered the command.
    :param Optional[str] args: Username to look up, with or without a leading `@`.

    :returns: str
    """
    target = (args or "").strip().split(" ", 1)[0].lstrip("@").lower()
    if not target:
        return emojize(f":eyes: seen who? try <b>!seen username</b> @{user_name}", language="en")
    if target == user_name.lower():
        return emojize(f":mirror: ur right here @{user_name}", language="en")
    redis = get_async_redis()
    if redis is None:
        return REDIS_UNAVAILABLE_RESPONSE
    try:
        seen = await redis.hgetall(seen_key(room_name, target))
    except Exception as e:
        mark_redis_failure(e, "reading last-seen")
        return REDIS_UNAVAILABLE_RESPONSE
    if not seen or not seen.get("at"):
        days = SEEN_TTL // 86400
        return emojize(f":ghost: haven't seen <b>{escape(target)}</b> in here for {days}+ days", language="en")
    ago = format_elapsed(time.time() - int(seen["at"]))
    message = f': "{escape(seen["msg"])}"' if seen.get("msg") else ""
    return emojize(f":eyes: <b>{escape(target)}</b> was last seen {ago} ago{message}", language="en")


async def yappers(room_name: str, args: Optional[str]) -> str:
    """
    The room's most talkative users today, or over the last week with `!yappers week`.

    :param str room_name: Room the command was sent from.
    :param Optional[str] args: `week` for the weekly board; anything else means today.

    :returns: str
    """
    weekly = (args or "").strip().lower() in ("week", "weekly", "w", "7d")
    days = YAPPERS_WEEK_DAYS if weekly else 1
    redis = get_async_redis()
    if redis is None:
        return REDIS_UNAVAILABLE_RESPONSE
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for days_ago in range(days):
                pipe.zrange(yappers_key(room_name, activity_day(days_ago=days_ago)), 0, -1, withscores=True)
            boards = await pipe.execute()
    except Exception as e:
        mark_redis_failure(e, "reading yappers")
        return REDIS_UNAVAILABLE_RESPONSE
    totals: Counter[str] = Counter()
    for board in boards:
        for name, score in board:
            totals[name] += int(score)
    period = f"last {days} days" if weekly else "today"
    if not totals:
        return emojize(f":zipper-mouth_face: nobody's said a word {period}", language="en")
    medals = [":1st_place_medal:", ":2nd_place_medal:", ":3rd_place_medal:"]
    lines = [
        f"{medals[i] if i < len(medals) else f'{i + 1}.'} {escape(name)}: {count:,}"
        for i, (name, count) in enumerate(sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:YAPPERS_LIMIT])
    ]
    header = f":speaking_head: <b>Biggest yappers {period}</b> ({sum(totals.values()):,} msgs)"
    return emojize("\n".join([f"\n\n{header}", *lines]), language="en")
