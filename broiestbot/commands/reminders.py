"""`!remindme <when> <text>`: reminders kept in Redis, so they survive a restart.

Each room's pending reminders live in one sorted set, `reminders:<room>`, scored by when they're
due. The bot polls the rooms it has joined every `REMINDER_POLL_INTERVAL` seconds (`Bot`'s
`_deliver_reminders`) and claims a due reminder with `ZREM` before posting it, so two bot processes
sharing the instance can never deliver the same one twice, and a dev bot never takes a reminder
meant for a production room it hasn't joined. A reminder that came due while the bot was down is
delivered late rather than dropped.
"""

import json
import re
import time
from html import escape
from typing import List, Optional, Tuple
from uuid import uuid4

from emoji import emojize
from logger import LOGGER
from redis_client import get_async_redis, mark_redis_failure

from config import (
    REMINDER_KEY_GRACE_DAYS,
    REMINDER_MAX_DELAY,
    REMINDER_MAX_LENGTH,
    REMINDER_MAX_PER_ROOM,
    REMINDER_MAX_PER_USER,
    REMINDER_MIN_DELAY,
)

from .activity import REDIS_UNAVAILABLE_RESPONSE, format_elapsed

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
# One `<number><unit>` term, e.g. `2h`, `30 min`, `1 week`. The lookahead stops `2 hot dogs`
# from reading as two hours.
_DURATION_TERM = re.compile(
    r"\s*(\d{1,4})\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?)(?![a-z])",
    re.IGNORECASE,
)


def reminders_key(room_name: str) -> str:
    """Redis sorted set of a room's pending reminders, scored by due time."""
    return f"reminders:{room_name.lower()}"


def parse_reminder(args: str) -> Optional[Tuple[int, str]]:
    """
    Split `!remindme` arguments into a delay and the reminder's text.

    Accepts one or more leading terms, optionally after `in` and joined by `and` or commas:
    `2h`, `1h30m`, `in 2 hours`, `1 day and 3 hours`.

    :param str args: Everything after `!remindme`.

    :returns: Optional[Tuple[int, str]] — `(seconds, text)`, or None if no delay leads the text.
    """
    rest = re.sub(r"^\s*in\s+", "", args, flags=re.IGNORECASE)
    seconds, matched = 0, False
    while True:
        term = _DURATION_TERM.match(rest)
        if not term:
            break
        matched = True
        seconds += int(term.group(1)) * _UNIT_SECONDS[term.group(2)[0].lower()]
        rest = rest[term.end() :]
        joiner = re.match(r"\s*(?:,|and\b)", rest, re.IGNORECASE)
        if joiner and _DURATION_TERM.match(rest[joiner.end() :]):
            rest = rest[joiner.end() :]
    if not matched:
        return None
    text = re.sub(r"^\s*(?:to\b|that\b|:|-)?\s*", "", rest, flags=re.IGNORECASE).strip()
    return seconds, text


async def create_reminder(room_name: str, user_name: str, args: Optional[str]) -> str:
    """
    Schedule a reminder (`!remindme 2h take the bins out`), or list your pending ones (`!remindme`).

    :param str room_name: Room the command was sent from, and where the reminder is posted.
    :param str user_name: User who triggered the command, who gets tagged.
    :param Optional[str] args: Delay & reminder text.

    :returns: str
    """
    if not (args or "").strip():
        return await list_reminders(room_name, user_name)
    parsed = parse_reminder(args or "")
    if parsed is None:
        return emojize(f":alarm_clock: when tho? try <b>!remindme 2h take the bins out</b> @{user_name}", language="en")
    seconds, text = parsed
    if not REMINDER_MIN_DELAY <= seconds <= REMINDER_MAX_DELAY:
        return emojize(
            f":alarm_clock: reminders go from {format_elapsed(REMINDER_MIN_DELAY)} to "
            f"{format_elapsed(REMINDER_MAX_DELAY)} out @{user_name}",
            language="en",
        )
    redis = get_async_redis()
    if redis is None:
        return REDIS_UNAVAILABLE_RESPONSE
    key = reminders_key(room_name)
    now = time.time()
    reminder = {
        "id": uuid4().hex[:8],
        "user": user_name,
        "text": text[:REMINDER_MAX_LENGTH],
        "set_at": int(now),
    }
    try:
        pending = [json.loads(member) for member in await redis.zrange(key, 0, -1)]
        if len(pending) >= REMINDER_MAX_PER_ROOM:
            return emojize(":alarm_clock: this room has too many reminders pending already", language="en")
        if sum(1 for item in pending if item.get("user", "").lower() == user_name.lower()) >= REMINDER_MAX_PER_USER:
            return emojize(
                f":alarm_clock: u already have {REMINDER_MAX_PER_USER} reminders pending @{user_name}", language="en"
            )
        due = int(now + seconds)
        async with redis.pipeline(transaction=False) as pipe:
            pipe.zadd(key, {json.dumps(reminder, separators=(",", ":")): due})
            pipe.zrange(key, -1, -1, withscores=True)
            _, latest = await pipe.execute()
        latest_due = int(latest[0][1]) if latest else due
        await redis.expireat(key, latest_due + REMINDER_KEY_GRACE_DAYS * 86400)
    except Exception as e:
        mark_redis_failure(e, "scheduling a reminder")
        return REDIS_UNAVAILABLE_RESPONSE
    about = f": {escape(reminder['text'])}" if reminder["text"] else ""
    return emojize(f":alarm_clock: ok @{user_name}, I'll remind u in {format_elapsed(seconds)}{about}", language="en")


async def list_reminders(room_name: str, user_name: str) -> str:
    """
    A user's pending reminders in this room, soonest first.

    :param str room_name: Room the command was sent from.
    :param str user_name: User whose reminders to list.

    :returns: str
    """
    redis = get_async_redis()
    if redis is None:
        return REDIS_UNAVAILABLE_RESPONSE
    try:
        pending = await redis.zrange(reminders_key(room_name), 0, -1, withscores=True)
    except Exception as e:
        mark_redis_failure(e, "listing reminders")
        return REDIS_UNAVAILABLE_RESPONSE
    now = time.time()
    lines = []
    for member, due in pending:
        reminder = json.loads(member)
        if reminder.get("user", "").lower() == user_name.lower():
            about = f": {escape(reminder['text'])}" if reminder.get("text") else ""
            lines.append(f"• in {format_elapsed(due - now)}{about}")
    if not lines:
        return emojize(
            f":alarm_clock: no reminders pending @{user_name}. set one with <b>!remindme 2h text</b>", language="en"
        )
    return emojize("\n".join([f"\n\n:alarm_clock: <b>Reminders for {escape(user_name)}</b>", *lines]), language="en")


async def pop_due_reminders(room_name: str, now: Optional[float] = None) -> List[Tuple[dict, float]]:
    """
    Claim every reminder in a room which has come due, removing it from Redis.

    A reminder is only returned if this call's `ZREM` removed it, so it's delivered exactly once.

    :param str room_name: Room to check.
    :param Optional[float] now: Defaults to the current time.

    :returns: List[Tuple[dict, float]] — `(reminder, due time)` pairs, oldest first.
    """
    redis = get_async_redis()
    if redis is None:
        return []
    key = reminders_key(room_name)
    now = time.time() if now is None else now
    claimed = []
    try:
        due = await redis.zrangebyscore(key, "-inf", now, withscores=True)
        for member, score in due:
            if await redis.zrem(key, member):
                try:
                    claimed.append((json.loads(member), score))
                except ValueError:
                    LOGGER.warning(f"Dropped unreadable reminder in `{room_name}`: {member!r}")
    except Exception as e:
        mark_redis_failure(e, "claiming due reminders")
    return claimed


def format_reminder(reminder: dict, due: float, now: Optional[float] = None) -> str:
    """
    The chat message delivering a reminder, noting how long ago it was set (and if it's late).

    :param dict reminder: Reminder as stored by `create_reminder`.
    :param float due: When the reminder was due.
    :param Optional[float] now: Defaults to the current time.

    :returns: str
    """
    now = time.time() if now is None else now
    text = escape(reminder.get("text") or "this")
    set_ago = format_elapsed(now - int(reminder.get("set_at") or due))
    late = f", {format_elapsed(now - due)} late, sorry" if now - due > 5 * 60 else ""
    return emojize(
        f":alarm_clock: @{reminder.get('user', '')} reminder: <b>{text}</b> (set {set_ago} ago{late})",
        language="en",
    )
