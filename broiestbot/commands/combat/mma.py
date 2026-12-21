"""MMA cards and fighter lookups from API-Sports' MMA feed, falling back to the LLM's web search.

The feed's field names are read defensively (`.get` throughout): API-Sports' MMA docs couldn't be
checked against a live response when this was written, and a missing field should cost a detail
of the reply, never the reply.
"""

import time
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Dict, List, Optional, Tuple

import pytz
from aiohttp import ClientError, ClientResponseError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from broiestbot.data.shared_cache import cache_get, cache_set
from broiestbot.data.timezones import get_preferred_timezone
from config import (
    API_SPORTS_KEY,
    MMA_CACHE_TTL,
    MMA_FIGHT_RESULTS_ENDPOINT,
    MMA_FIGHTERS_ENDPOINT,
    MMA_FIGHTS_ENDPOINT,
    MMA_HTTP_HEADERS,
    MMA_MAX_BOUTS,
    MMA_RECENT_RESULTS_HOURS,
    MMA_UPCOMING_WINDOW_DAYS,
)

from .boxing import llm_fight_card, llm_fighter_lookup

#: Statuses of a fight which is over and has a result.
FINISHED_STATUSES = frozenset({"FT"})
#: Statuses of a fight which hasn't started yet.
SCHEDULED_STATUSES = frozenset({"NS", "PF", "IN"})
#: Statuses of a fight which won't happen as scheduled.
CANCELLED_STATUSES = frozenset({"CANC", "PST", "WO"})

#: Longest gap between consecutive fights on one card.
_EVENT_SPAN = timedelta(hours=12)

#: Season year -> `(expires_at, fights)`, cached for `MMA_CACHE_TTL`.
_SEASON_CACHE: Dict[int, Tuple[float, List[dict]]] = {}


# ---------------------------------------------------------------------------------------------
# !mma
# ---------------------------------------------------------------------------------------------


async def mma_card(room_name: str, user_name: str) -> Optional[str]:
    """
    The next MMA card, led by the results of any card finished in the last `MMA_RECENT_RESULTS_HOURS`.

    :param str room_name: Room the command was sent from.
    :param str user_name: User who triggered the command.

    :returns: Optional[str]
    """
    tz_name = await get_preferred_timezone(room_name, user_name)
    fights = await fetch_nearby_fights() if API_SPORTS_KEY else None
    if fights is None:
        return await llm_fight_card("MMA", room_name, user_name, tz_name)
    now = datetime.now(timezone.utc)
    events = group_events(fights)
    recent = [event for event in events if _is_recent_result(event, now)]
    upcoming = next((event for event in events if _is_upcoming(event, now)), None)
    if not recent and upcoming is None:
        return f"@{user_name} no MMA cards in the next {MMA_UPCOMING_WINDOW_DAYS} days"
    sections = [format_results(event) for event in recent[-1:]]
    if upcoming:
        sections.append(format_card(upcoming, tz_name))
    return emojize("\n" + "\n\n".join(sections), language="en")


async def fetch_nearby_fights() -> Optional[List[dict]]:
    """
    Fights from this season, plus next season's late in the year so a January card isn't missed.

    :returns: Optional[List[dict]] — None if the feed couldn't be read at all.
    """
    now = datetime.now(timezone.utc)
    seasons = [now.year]
    if (now + timedelta(days=MMA_UPCOMING_WINDOW_DAYS)).year != now.year:
        seasons.append(now.year + 1)
    fights: List[dict] = []
    for season in seasons:
        season_fights = await fetch_season_fights(season)
        if season_fights is None:
            return None
        fights.extend(season_fights)
    return fights


async def fetch_season_fights(season: int) -> Optional[List[dict]]:
    """
    Every fight API-Sports lists for a season, cached for `MMA_CACHE_TTL`.

    :param int season: Season year.

    :returns: Optional[List[dict]]
    """
    cached = _SEASON_CACHE.get(season)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    # The free plan allows 100 requests a day, so a season fetched before a restart is reused.
    shared = await cache_get(f"mma:season:{season}")
    if shared is not None:
        fights, ttl = shared
        _SEASON_CACHE[season] = (time.monotonic() + ttl, fights)
        return fights
    body = await _get_json(MMA_FIGHTS_ENDPOINT, {"season": season})
    if body is None:
        return None
    fights = body.get("response") or []
    _SEASON_CACHE[season] = (time.monotonic() + MMA_CACHE_TTL, fights)
    await cache_set(f"mma:season:{season}", fights, MMA_CACHE_TTL)
    return fights


def group_events(fights: List[dict]) -> List[List[dict]]:
    """
    Group fights into events by card name (`slug`), soonest event first.

    Fights sharing a slug belong to one event when they're within `_EVENT_SPAN` of the card's
    previous fight. The date can't be the key: a US evening card runs past midnight UTC, and a
    generic slug may be reused by a later event.

    :param List[dict] fights: Fights from the feed.

    :returns: List[List[dict]] — each event's fights in running order, main event first.
    """
    events: List[List[dict]] = []
    open_events: Dict[str, List[dict]] = {}
    for fight in sorted(fights, key=_timestamp):
        slug = fight.get("slug") or "MMA"
        event = open_events.get(slug)
        if event is None or _timestamp(fight) - _timestamp(event[-1]) > _EVENT_SPAN.total_seconds():
            event = []
            events.append(event)
            open_events[slug] = event
        event.append(fight)
    # A card runs prelims first and ends on the main event, so the latest fight headlines it;
    # anything flagged `is_main` is promoted ahead of the prelims either way.
    return [sorted(event, key=lambda f: (not f.get("is_main"), -_timestamp(f))) for event in events]


def _is_upcoming(event: List[dict], now: datetime) -> bool:
    horizon = now + timedelta(days=MMA_UPCOMING_WINDOW_DAYS)
    return any(
        _status(fight) in SCHEDULED_STATUSES and now.timestamp() - 6 * 3600 <= _timestamp(fight) <= horizon.timestamp()
        for fight in event
    )


def _is_recent_result(event: List[dict], now: datetime) -> bool:
    cutoff = (now - timedelta(hours=MMA_RECENT_RESULTS_HOURS)).timestamp()
    finished = [fight for fight in event if _status(fight) in FINISHED_STATUSES]
    return bool(finished) and all(_timestamp(fight) >= cutoff for fight in finished)


def format_card(event: List[dict], tz_name: str) -> str:
    """
    An upcoming card: its name and start in the user's timezone, then its bouts.

    :param List[dict] event: The event's fights, main event first.
    :param str tz_name: User's preferred IANA timezone.

    :returns: str
    """
    scheduled = [fight for fight in event if _status(fight) not in CANCELLED_STATUSES]
    start = min(_timestamp(fight) for fight in scheduled or event)
    lines = [f":boxing_glove: <b>{escape(event[0].get('slug') or 'MMA')}</b>", f"<i>{_format_time(start, tz_name)}</i>"]
    for fight in scheduled[:MMA_MAX_BOUTS]:
        first, second = _fighter_names(fight)
        category = fight.get("category")
        suffix = f" <i>({escape(category)})</i>" if category else ""
        lines.append(f"{escape(first)} vs {escape(second)}{suffix}")
    return "\n".join(lines)


def format_results(event: List[dict]) -> str:
    """
    A finished card's results, winner first.

    :param List[dict] event: The event's fights, main event first.

    :returns: str
    """
    lines = [f":trophy: <b>{escape(event[0].get('slug') or 'MMA')}</b> results"]
    for fight in [fight for fight in event if _status(fight) in FINISHED_STATUSES][:MMA_MAX_BOUTS]:
        lines.append(_format_outcome(fight))
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------
# !fight
# ---------------------------------------------------------------------------------------------


async def fighter_lookup(room_name: str, user_name: str, args: Optional[str]) -> Optional[str]:
    """
    A fighter's last result and next bout: from the MMA feed when it knows them, otherwise the LLM.

    "What happened in the Wilder fight" is a boxing question the MMA feed can't answer, so any
    name it doesn't find goes to web search.

    :param str room_name: Room the command was sent from.
    :param str user_name: User who triggered the command.
    :param Optional[str] args: Fighter's name.

    :returns: Optional[str]
    """
    name = " ".join((args or "").split())
    if len(name) < 3:
        return f"@{user_name} usage: !fight wilder"
    tz_name = await get_preferred_timezone(room_name, user_name)
    if API_SPORTS_KEY:
        reply = await _mma_fighter_summary(name, tz_name)
        if reply:
            return reply
    sport = "boxing or MMA" if API_SPORTS_KEY else "combat sports (boxing or MMA)"
    return await llm_fighter_lookup(sport, name, room_name, user_name, tz_name)


async def _mma_fighter_summary(name: str, tz_name: str) -> Optional[str]:
    """
    Summarise a fighter's last and next fight from the MMA feed.

    :param str name: Fighter's name as typed in chat.
    :param str tz_name: User's preferred IANA timezone.

    :returns: Optional[str] — None when the feed doesn't know them, or has nothing to say.
    """
    body = await _get_json(MMA_FIGHTERS_ENDPOINT, {"search": name})
    fighters = (body or {}).get("response") or []
    if not fighters:
        return None
    fighter = fighters[0]
    fighter_id = fighter.get("id")
    fights = await _fetch_fighter_fights(fighter_id)
    if not fights:
        return None
    last = next((fight for fight in reversed(fights) if _status(fight) in FINISHED_STATUSES), None)
    upcoming = next((fight for fight in fights if _status(fight) in SCHEDULED_STATUSES), None)
    lines = [f":boxing_glove: <b>{escape(fighter.get('name') or name)}</b>"]
    if last:
        result = await _fetch_result(last.get("id"))
        lines.append(f"last: {_format_outcome(last, result)} <i>({_format_time(_timestamp(last), tz_name)})</i>")
    if upcoming:
        first, second = _fighter_names(upcoming)
        event = escape(upcoming.get("slug") or "")
        lines.append(
            f"next: {escape(first)} vs {escape(second)}, {event} <i>({_format_time(_timestamp(upcoming), tz_name)})</i>"
        )
    return emojize("\n" + "\n".join(lines), language="en") if len(lines) > 1 else None


async def _fetch_fighter_fights(fighter_id: Optional[int]) -> List[dict]:
    """
    A fighter's fights around now, oldest first, fetching as few seasons as it takes.

    The current season always; last season only when this one has no result yet (most fighters
    compete two or three times a year); next season only when the upcoming window crosses into it.
    Each season is one request against a 100-a-day free plan.

    :param Optional[int] fighter_id: Fighter ID.

    :returns: List[dict]
    """
    if fighter_id is None:
        return []
    now = datetime.now(timezone.utc)

    async def season_fights(season: int) -> List[dict]:
        body = await _get_json(MMA_FIGHTS_ENDPOINT, {"fighter": fighter_id, "season": season})
        return (body or {}).get("response") or []

    fights = await season_fights(now.year)
    if not any(_status(fight) in FINISHED_STATUSES for fight in fights):
        fights += await season_fights(now.year - 1)
    late_in_year = (now + timedelta(days=MMA_UPCOMING_WINDOW_DAYS)).year != now.year
    if late_in_year and not any(_status(fight) in SCHEDULED_STATUSES for fight in fights):
        fights += await season_fights(now.year + 1)
    return sorted(fights, key=_timestamp)


async def _fetch_result(fight_id: Optional[int]) -> Optional[dict]:
    """
    How a finished fight ended (method, round, time), if the feed has it.

    :param Optional[int] fight_id: Fight ID.

    :returns: Optional[dict]
    """
    if fight_id is None:
        return None
    body = await _get_json(MMA_FIGHT_RESULTS_ENDPOINT, {"id": fight_id})
    results = (body or {}).get("response") or []
    return results[0] if results else None


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------


async def _get_json(url: str, params: dict) -> Optional[dict]:
    """
    GET an API-Sports endpoint, returning its body, or None on any failure.

    API-Sports reports quota and auth problems as a 200 with a non-empty `errors` object, so that's
    treated as a failure too.

    :param str url: Endpoint.
    :param dict params: Query parameters.

    :returns: Optional[dict]
    """
    try:
        session = await get_http_session()
        async with session.get(url, headers=MMA_HTTP_HEADERS, params=params) as resp:
            resp.raise_for_status()
            body = await resp.json(content_type=None)
    except ClientResponseError as e:
        LOGGER.error(f"MMA API returned {e.status} for {url} {params}: {e.message}")
        return None
    except ClientError as e:
        LOGGER.error(f"ClientError fetching {url} {params}: {e}")
        return None
    except ValueError as e:
        LOGGER.error(f"Unreadable MMA API response for {url} {params}: {e}")
        return None
    if not isinstance(body, dict):
        return None
    if body.get("errors"):
        LOGGER.error(f"MMA API errors for {url} {params}: {body['errors']}")
        return None
    return body


def _timestamp(fight: dict) -> float:
    timestamp = fight.get("timestamp")
    if isinstance(timestamp, (int, float)):
        return float(timestamp)
    try:
        return datetime.fromisoformat(fight.get("date") or "").timestamp()
    except ValueError:
        return 0.0


def _status(fight: dict) -> str:
    return ((fight.get("status") or {}).get("short") or "").upper()


def _fighter_names(fight: dict) -> Tuple[str, str]:
    fighters = fight.get("fighters") or {}
    return (
        (fighters.get("first") or {}).get("name") or "TBA",
        (fighters.get("second") or {}).get("name") or "TBA",
    )


def _format_outcome(fight: dict, result: Optional[dict] = None) -> str:
    """
    `<b>Winner</b> def. Loser (KO/TKO, R2 3:21)`, or `A vs B (draw)` with no winner flagged.

    :param dict fight: A finished fight.
    :param Optional[dict] result: The fight's `fights/results` entry, if fetched.

    :returns: str
    """
    fighters = fight.get("fighters") or {}
    first, second = fighters.get("first") or {}, fighters.get("second") or {}
    if second.get("winner") and not first.get("winner"):
        first, second = second, first
    first_name, second_name = escape(first.get("name") or "TBA"), escape(second.get("name") or "TBA")
    details = _result_details(result)
    if not first.get("winner"):
        return f"{first_name} vs {second_name} ({details or 'no winner'})"
    return f"<b>{first_name}</b> def. {second_name}" + (f" ({details})" if details else "")


def _result_details(result: Optional[dict]) -> str:
    if not result:
        return ""
    method = result.get("won_type") or result.get("method")
    round_number = result.get("round")
    minute = result.get("minute")
    parts = [escape(str(method))] if method else []
    if round_number:
        parts.append(f"R{escape(str(round_number))}" + (f" {escape(str(minute))}" if minute else ""))
    return ", ".join(parts)


def _format_time(timestamp: float, tz_name: str) -> str:
    local = datetime.fromtimestamp(timestamp, pytz.timezone(tz_name))
    return local.strftime("%a %b %-d, %-I:%M%p %Z").replace("AM", "am").replace("PM", "pm")
