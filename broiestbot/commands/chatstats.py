"""Recaps and stats built from the room's own persisted chat logs (`!tldr`, `!wrapped`)."""

import asyncio
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from emoji import emojize
from logger import LOGGER
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from broiestbot.data.timezones import get_preferred_timezone
from config import (
    CHATANGO_BOTS,
    TLDR_COOLDOWN_SECONDS,
    TLDR_DEFAULT_MESSAGES,
    TLDR_MAX_CHARS,
    TLDR_MAX_LOOKBACK_HOURS,
    TLDR_MAX_MESSAGES,
    TLDR_MIN_MESSAGES,
    WRAPPED_CACHE_SECONDS,
    WRAPPED_MAX_SCANNED_MESSAGES,
    WRAPPED_STOPWORDS,
    WRAPPED_TOP_CHATTERS,
    WRAPPED_TOP_WORDS,
)
from database import async_session
from database.models import Chat

from .llm import ask_llm

#: Bot accounts, compared case-insensitively. Their messages are neither recapped nor counted.
_BOT_NAMES = frozenset(name.lower() for name in CHATANGO_BOTS)

#: Room name -> `time.monotonic()` of its last `!tldr`, enforcing `TLDR_COOLDOWN_SECONDS`.
_TLDR_LAST_RUN: Dict[str, float] = {}
_TLDR_PENDING: set[str] = set()
_ROOM_WRAPPED_CACHE: dict[str, tuple[int, float, str]] = {}

_URL_REGEX = re.compile(r"\S+://\S+|www\.\S+", re.IGNORECASE)
_MENTION_REGEX = re.compile(r"@(\w+)")
_WORD_REGEX = re.compile(r"[a-z][a-z']{2,}")

_TLDR_PROMPT = """Somebody in the chat room just asked what they missed. Below is a transcript of the \
room's recent messages, oldest first, one per line as `username: message`.

Summarise it in 3 to 6 short bullet points: the main topics, who said what, and anything notable \
(arguments, results, links people shared). Name the chatters by username. Answer from the transcript \
alone; don't search the web. Keep it short, it's going into a chat room.

<transcript>
{transcript}
</transcript>"""


@dataclass(frozen=True)
class ChatLine:
    """One persisted chat message, as far as a recap cares."""

    username: str
    message: str
    created_at: Optional[datetime]


def _is_countable(username: str, message: str) -> bool:
    """
    Whether a message belongs in a recap or a stat: not a bot's, and not a `!command`.

    :param str username: Author of the message.
    :param str message: Message body.

    :returns: bool
    """
    return username.lower() not in _BOT_NAMES and not message.lstrip().startswith("!")


# ---------------------------------------------------------------------------------------------
# !tldr
# ---------------------------------------------------------------------------------------------


async def tldr_recap(room_name: str, user_name: str) -> Optional[str]:
    """
    Summarise what the caller missed in this room.

    :param str room_name: Room the command was sent from.
    :param str user_name: User who asked for the recap.

    :returns: Optional[str]
    """
    elapsed = _tldr_cooling_down_for(room_name)
    if elapsed:
        return f"@{user_name} just did a recap {elapsed}s ago, scroll up"
    if room_name in _TLDR_PENDING:
        return f"@{user_name} already working on a recap"
    _TLDR_PENDING.add(room_name)
    try:
        return await _summarize_room(room_name, user_name)
    finally:
        _TLDR_PENDING.discard(room_name)


async def _summarize_room(room_name: str, user_name: str) -> Optional[str]:
    lines = await _fetch_recent_chat_lines(room_name, TLDR_MAX_MESSAGES)
    if lines is None:
        return emojize(f":warning: couldn't read the chat logs, sry @{user_name} :warning:", language="en")
    window = select_tldr_window(lines, user_name)
    if not window:
        return f"@{user_name} nothing to recap, it's been dead in here"
    LOGGER.info(f"Recapping {len(window)} messages in {room_name} for @{user_name}")
    summary = await ask_llm(_TLDR_PROMPT.format(transcript=build_transcript(window)), user_name, room_name, silent_failure=True)
    if not summary:
        # A failed request shouldn't cost the room its next attempt.
        return None
    _TLDR_LAST_RUN[room_name] = time.monotonic()
    return f"@{user_name} here's what u missed:{summary}"


def _tldr_cooling_down_for(room_name: str) -> int:
    """
    Seconds since this room's last recap, if it is still cooling down; 0 when a recap is allowed.

    :param str room_name: Room the command was sent from.

    :returns: int
    """
    last_run = _TLDR_LAST_RUN.get(room_name)
    if last_run is None:
        return 0
    elapsed = time.monotonic() - last_run
    if elapsed >= TLDR_COOLDOWN_SECONDS:
        return 0
    return max(int(elapsed), 1)


def select_tldr_window(lines: Sequence[ChatLine], user_name: str) -> List[ChatLine]:
    """
    Choose which recent messages a recap covers.

    When the caller spoke recently, they missed only what came after their last message, so that's
    the window: "catch me up". Recency is judged against the newest message rather than the clock,
    so the DB server's timezone never matters. A window too short to be worth summarising (they
    spoke a moment ago) or no recent message from them falls back to the room's last
    `TLDR_DEFAULT_MESSAGES`.

    :param Sequence[ChatLine] lines: Recent messages in the room, oldest first.
    :param str user_name: User who asked for the recap.

    :returns: List[ChatLine] — oldest first.
    """
    countable = [line for line in lines if _is_countable(line.username, line.message)]
    if not countable:
        return []
    newest = countable[-1].created_at
    for index in range(len(countable) - 1, -1, -1):
        line = countable[index]
        if line.username.lower() != user_name.lower():
            continue
        recent = (
            newest is None
            or line.created_at is None
            or newest - line.created_at <= timedelta(hours=TLDR_MAX_LOOKBACK_HOURS)
        )
        missed = countable[index + 1 :]
        if recent and len(missed) >= TLDR_MIN_MESSAGES:
            return missed
        break
    return countable[-TLDR_DEFAULT_MESSAGES:]


def build_transcript(lines: Sequence[ChatLine], max_chars: int = TLDR_MAX_CHARS) -> str:
    """
    Render messages as `username: message` lines, dropping the oldest until they fit `max_chars`.

    :param Sequence[ChatLine] lines: Messages to render, oldest first.
    :param int max_chars: Character budget for the whole transcript.

    :returns: str
    """
    rendered: List[str] = []
    total = 0
    for line in reversed(lines):
        text = f"{line.username}: {' '.join(line.message.split())}"
        if total + len(text) + 1 > max_chars and rendered:
            break
        rendered.append(text[:max_chars])
        total += len(text) + 1
    return "\n".join(reversed(rendered))


async def _fetch_recent_chat_lines(room_name: str, limit: int) -> Optional[List[ChatLine]]:
    """
    Fetch a room's most recent persisted messages.

    :param str room_name: Room to read.
    :param int limit: Maximum number of messages.

    :returns: Optional[List[ChatLine]] — oldest first, or None if the database couldn't be read.
    """
    try:
        async with async_session() as db:
            result = await db.execute(
                select(Chat.username, Chat.message, Chat.created_at)
                .where(Chat.room == room_name)
                .order_by(Chat.id.desc())
                .limit(limit)
            )
            rows = result.all()
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError reading chat logs for {room_name}: {e}")
        return None
    return [ChatLine(username, message, created_at) for username, message, created_at in reversed(rows)]


# ---------------------------------------------------------------------------------------------
# !wrapped
# ---------------------------------------------------------------------------------------------


async def chat_wrapped(room_name: str, user_name: str, args: Optional[str] = None) -> Optional[str]:
    """
    A year-in-review card for a chatter (`!wrapped [user]`) or the whole room (`!wrapped room`).

    :param str room_name: Room the command was sent from; stats cover only this room.
    :param str user_name: User who triggered the command.
    :param Optional[str] args: `room`, another chatter's username, or nothing for the caller.

    :returns: Optional[str]
    """
    target = (args or "").strip().lstrip("@").split(" ")[0]
    year_start = datetime(datetime.now(timezone.utc).year, 1, 1)
    try:
        if target.lower() == "room":
            cached = _ROOM_WRAPPED_CACHE.get(room_name)
            if cached and cached[0] == year_start.year and cached[1] > time.monotonic():
                return cached[2]
            result = await _room_wrapped(room_name, user_name, year_start)
            if not result.startswith("@"):
                _ROOM_WRAPPED_CACHE[room_name] = (year_start.year, time.monotonic() + WRAPPED_CACHE_SECONDS, result)
            return result
        return await _user_wrapped(room_name, user_name, target or user_name, year_start)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError building wrapped for {target or user_name} in {room_name}: {e}")
        return emojize(f":warning: couldn't read the chat logs, sry @{user_name} :warning:", language="en")


def _wrapped_filters(room_name: str, since: datetime) -> tuple:
    """Count the same speakers and lines in every wrapped statistic."""
    return (Chat.room == room_name, Chat.created_at >= since, func.lower(Chat.username).not_in(_BOT_NAMES),
            func.ltrim(Chat.message).not_like("!%"))


async def _user_wrapped(room_name: str, user_name: str, target: str, year_start: datetime) -> str:
    """
    Build one chatter's card.

    :param str room_name: Room the stats cover.
    :param str user_name: User who triggered the command.
    :param str target: Chatter the card is about.
    :param datetime year_start: Start of the window.

    :returns: str
    """
    async with async_session() as db:
        leaderboard = await _fetch_chatter_counts(db, room_name, year_start)
        ranked = [name for name, _ in leaderboard]
        match = next((name for name in ranked if name.lower() == target.lower()), None)
        if match is None:
            return f"@{user_name} no chats from {escape(target)} in here this year"
        count = dict(leaderboard)[match]
        user_filter = (*_wrapped_filters(room_name, year_start), Chat.username == match)
        hours = await db.execute(
            select(func.hour(Chat.created_at), func.count())
            .where(*user_filter)
            .group_by(func.hour(Chat.created_at))
        )
        first_seen = await db.scalar(select(func.min(Chat.created_at)).where(Chat.room == room_name, Chat.username == match))
        messages = await db.scalars(
            select(Chat.message)
            .where(*user_filter)
            .order_by(Chat.id.desc())
            .limit(WRAPPED_MAX_SCANNED_MESSAGES)
        )
        message_list = list(messages)
    tz_name = await get_preferred_timezone(room_name, user_name)
    busiest_hour = busiest_local_hour(hours.all(), tz_name)
    words, mentions = await asyncio.to_thread(count_words_and_mentions, message_list, exclude_mentions={match})
    lines = [
        f":wrapped_gift: <b>{escape(match)}'s {year_start.year} wrapped</b>",
        f":speech_balloon: {count:,} messages (#{ranked.index(match) + 1} in the room)",
    ]
    if busiest_hour is not None:
        lines.append(f":alarm_clock: most active around {format_hour(busiest_hour)}")
    if words:
        lines.append(f":fire: top words: {', '.join(escape(word) for word, _ in words)}")
    if mentions:
        lines.append(f":handshake: ride or die: @{escape(mentions[0][0])}")
    if first_seen:
        lines.append(f":calendar: chatting here since {first_seen.strftime('%b %Y')}")
    return emojize("\n" + "\n".join(lines), language="en")


async def _room_wrapped(room_name: str, user_name: str, year_start: datetime) -> str:
    """
    Build the whole room's card.

    :param str room_name: Room the stats cover.
    :param str user_name: User who triggered the command.
    :param datetime year_start: Start of the window.

    :returns: str
    """
    async with async_session() as db:
        leaderboard = await _fetch_chatter_counts(db, room_name, year_start)
        if not leaderboard:
            return f"@{user_name} nobody's said anything in here this year"
        day = func.date(Chat.created_at)
        busiest_day = (
            await db.execute(
                select(day, func.count())
                .where(*_wrapped_filters(room_name, year_start))
                .group_by(day)
                .order_by(func.count().desc())
                .limit(1)
            )
        ).first()
        messages = await db.scalars(
            select(Chat.message)
            .where(*_wrapped_filters(room_name, year_start))
            .order_by(Chat.id.desc())
            .limit(WRAPPED_MAX_SCANNED_MESSAGES)
        )
        message_list = list(messages)
    words, _ = await asyncio.to_thread(count_words_and_mentions, message_list)
    total = sum(count for _, count in leaderboard)
    top_chatters = ", ".join(f"{escape(name)} ({count:,})" for name, count in leaderboard[:WRAPPED_TOP_CHATTERS])
    lines = [
        f":wrapped_gift: <b>{escape(room_name)}'s {year_start.year} wrapped</b>",
        f":speech_balloon: {total:,} messages from {len(leaderboard):,} chatters",
        f":crown: top chatters: {top_chatters}",
    ]
    if busiest_day:
        lines.append(f":calendar: busiest day: {busiest_day[0].strftime('%b %-d')} ({busiest_day[1]:,} messages)")
    if words:
        lines.append(f":fire: top words: {', '.join(escape(word) for word, _ in words)}")
    return emojize("\n" + "\n".join(lines), language="en")


async def _fetch_chatter_counts(db, room_name: str, since: datetime) -> List[Tuple[str, int]]:
    """
    Count each chatter's messages in a room, busiest first, leaving out bots and `!commands`.

    :param db: Open `AsyncSession`.
    :param str room_name: Room to count.
    :param datetime since: Start of the window.

    :returns: List[Tuple[str, int]]
    """
    count = func.count().label("count")
    result = await db.execute(
        select(Chat.username, count)
        .where(*_wrapped_filters(room_name, since))
        .group_by(Chat.username)
        .order_by(count.desc())
    )
    return [(name, total) for name, total in result.all() if name.lower() not in _BOT_NAMES]


def busiest_local_hour(hour_counts: Iterable[Tuple[int, int]], tz_name: str) -> Optional[int]:
    """
    Find the busiest hour of the day, shifted from the DB's UTC into the user's own clock.

    The shift uses today's UTC offset, so a DST zone may be an hour out for half the year's
    messages. That's an acceptable blur for "most active around 9pm", and it avoids depending on
    MySQL's timezone tables being loaded.

    :param Iterable[Tuple[int, int]] hour_counts: `(utc_hour, count)` pairs.
    :param str tz_name: IANA timezone to report in.

    :returns: Optional[int] — local hour 0-23, or None without data.
    """
    counts = [(hour, total) for hour, total in hour_counts if hour is not None]
    if not counts:
        return None
    busiest_utc_hour = max(counts, key=lambda pair: pair[1])[0]
    offset = datetime.now(ZoneInfo(tz_name)).utcoffset() or timedelta(0)
    return (busiest_utc_hour + int(offset.total_seconds() // 3600)) % 24


def format_hour(hour: int) -> str:
    """
    Format a 0-23 hour as a 12-hour clock time, ie: `9pm`.

    :param int hour: Hour of the day.

    :returns: str
    """
    suffix = "am" if hour < 12 else "pm"
    return f"{hour % 12 or 12}{suffix}"


def count_words_and_mentions(
    messages: Iterable[str], exclude_mentions: Iterable[str] = ()
) -> Tuple[List[Tuple[str, int]], List[Tuple[str, int]]]:
    """
    Tally the most used words and most `@`-mentioned chatters across messages.

    Links are stripped before counting, `@mentions` are tallied separately from words, and
    `WRAPPED_STOPWORDS` and bot accounts are ignored.

    :param Iterable[str] messages: Message bodies.
    :param Iterable[str] exclude_mentions: Usernames never reported as a mention (ie: the card's owner).

    :returns: Tuple of the top `WRAPPED_TOP_WORDS` words and every mention, each as `(term, count)`.
    """
    excluded = {name.lower() for name in exclude_mentions} | _BOT_NAMES
    words: Counter = Counter()
    mentions: Counter = Counter()
    for message in messages:
        if message.lstrip().startswith("!"):
            continue
        text = _URL_REGEX.sub(" ", message)
        for mention in _MENTION_REGEX.findall(text):
            if mention.lower() not in excluded:
                mentions[mention.lower()] += 1
        text = _MENTION_REGEX.sub(" ", text).lower()
        words.update(word for word in _WORD_REGEX.findall(text) if word not in WRAPPED_STOPWORDS)
    return words.most_common(WRAPPED_TOP_WORDS), mentions.most_common()
