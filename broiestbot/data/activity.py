"""Per-room chat activity kept in Redis: who was last seen when (`!seen`), & daily counts (`!yappers`).

Recorded for every message alongside the chat log, so it never holds up a reply. All of it expires:
a last-seen entry `SEEN_TTL` after the user's last message, a day's counts after
`YAPPERS_RETENTION_DAYS`. Keys are per room, so `!seen` never leaks what was said in another room.
"""

import time
from datetime import datetime, timedelta
from typing import Optional

from chatango import User
from redis_client import get_async_redis, mark_redis_failure

from config import (
    CHATANGO_BOTS,
    SEEN_SNIPPET_LENGTH,
    SEEN_TTL,
    TIMEZONE_US_EASTERN,
    YAPPERS_RETENTION_DAYS,
)

_BOT_NAMES = {name.lower() for name in CHATANGO_BOTS}


def seen_key(room_name: str, user_name: str) -> str:
    """Redis hash holding a user's last message in a room."""
    return f"seen:{room_name.lower()}:{user_name.lower()}"


def yappers_key(room_name: str, day: str) -> str:
    """Redis sorted set counting each user's messages in a room on one (US Eastern) day."""
    return f"yappers:{room_name.lower()}:{day}"


def activity_day(now: Optional[datetime] = None, days_ago: int = 0) -> str:
    """
    The US Eastern date activity at `now` is counted against, or a day that many days before it.

    :param Optional[datetime] now: Defaults to the current time.
    :param int days_ago: Days to step back.

    :returns: str
    """
    local = (now or datetime.now(tz=TIMEZONE_US_EASTERN)).astimezone(TIMEZONE_US_EASTERN)
    return (local.date() - timedelta(days=days_ago)).isoformat()


def tracks_activity(user: User, bot_username: str) -> bool:
    """
    Whether a sender's activity is worth recording: not an anon, whose name changes, nor a bot.

    :param User user: Sender of the message.
    :param str bot_username: Lowercased username of the running bot.

    :returns: bool
    """
    name = (user.name or "").lower()
    return bool(name) and getattr(user, "isanon", False) is not True and name not in _BOT_NAMES | {bot_username}


async def record_activity(room_name: str, user: User, body: str, bot_username: str) -> None:
    """
    Record a message as its sender's last-seen, and count it towards today's `!yappers`.

    `!commands` update last-seen but aren't counted as chatter.

    :param str room_name: Lowercased name of the room the message was sent in.
    :param User user: Sender of the message.
    :param str body: Message text.
    :param str bot_username: Lowercased username of the running bot.

    :returns: None
    """
    if not tracks_activity(user, bot_username):
        return
    redis = get_async_redis()
    if redis is None:
        return
    user_name = user.name.lower()
    snippet = " ".join((body or "").split())[:SEEN_SNIPPET_LENGTH]
    try:
        async with redis.pipeline(transaction=False) as pipe:
            pipe.hset(seen_key(room_name, user_name), mapping={"at": int(time.time()), "msg": snippet})
            pipe.expire(seen_key(room_name, user_name), SEEN_TTL)
            if not snippet.startswith("!"):
                key = yappers_key(room_name, activity_day())
                pipe.zincrby(key, 1, user_name)
                pipe.expire(key, YAPPERS_RETENTION_DAYS * 24 * 60 * 60)
            await pipe.execute()
    except Exception as e:
        mark_redis_failure(e, "recording chat activity")
