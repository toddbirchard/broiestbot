"""Boxing (and MMA fallback) lookups answered by the LLM's web search.

There is no usable free boxing API, so these prompts ask the model to search instead. The same
path stands in for the MMA feed when `API_SPORTS_KEY` isn't configured or the feed fails.
"""

import time
from datetime import datetime
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

from broiestbot.commands.llm import ask_llm
from broiestbot.data.shared_cache import cache_get, cache_set
from broiestbot.data.timezones import get_preferred_timezone
from config import BOXING_CACHE_TTL

#: `(sport, timezone)` -> `(expires_at, reply)` for card lookups, which every room shares.
_CARD_CACHE: Dict[Tuple[str, str], Tuple[float, str]] = {}

_CARD_PROMPT = """Search the web for the next major professional {sport} card within the next three weeks.

Reply with: the headliners, venue and city, the date, and the main card's start time in the \
{tz_label} timezone (today is {today} there). Then list up to five bouts on the card in running order, \
main event first, with weight class. If a notable {sport} card happened in the last 48 hours, lead with \
its main results (winner, method, round) before the upcoming card.

Keep it tight: short lines, no preamble, no sign-off. It's going into a chat room."""

_FIGHTER_PROMPT = """Search the web for the {sport} fighter "{name}".

Reply with: their most recent fight (opponent, date, result, method and round) and their next \
scheduled fight (opponent, date, venue), if one is announced. Today is {today} in the {tz_label} \
timezone. If you can't identify the fighter, say so in one line rather than guessing.

Keep it to a few short lines, no preamble. It's going into a chat room."""


async def boxing_card(room_name: str, user_name: str) -> Optional[str]:
    """
    The next major boxing card (`!boxing`), with start time in the caller's timezone.

    :param str room_name: Room the command was sent from.
    :param str user_name: User who triggered the command.

    :returns: Optional[str]
    """
    tz_name = await get_preferred_timezone(room_name, user_name)
    return await llm_fight_card("boxing", room_name, user_name, tz_name)


async def llm_fight_card(sport: str, room_name: str, user_name: str, tz_name: str) -> Optional[str]:
    """
    The next major card for a combat sport, looked up by the LLM's web search.

    :param str sport: `boxing` or `MMA`, as it should read in the prompt.
    :param str room_name: Room the command was sent from, whose persona answers.
    :param str user_name: User who triggered the command.
    :param str tz_name: IANA timezone the start time should be given in.

    :returns: Optional[str]
    """
    key = (sport, tz_name)
    cached = _CARD_CACHE.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    shared_key = f"fightcard:{sport.lower()}:{tz_name}"
    shared = await cache_get(shared_key)
    if shared is not None and isinstance(shared[0], str):
        _CARD_CACHE[key] = (time.monotonic() + shared[1], shared[0])
        return shared[0]
    prompt = _CARD_PROMPT.format(sport=sport, **_clock(tz_name))
    reply = await ask_llm(prompt, user_name, room_name)
    # Only a real answer is cached. `format_response_for_html` prefixes every model reply with
    # newlines; the in-persona error replies from `ask_llm` (rate limit, outage) carry none.
    if reply and reply.startswith("\n"):
        _CARD_CACHE[key] = (time.monotonic() + BOXING_CACHE_TTL, reply)
        await cache_set(shared_key, reply, BOXING_CACHE_TTL)
    return reply


async def llm_fighter_lookup(sport: str, name: str, room_name: str, user_name: str, tz_name: str) -> Optional[str]:
    """
    A fighter's last and next fight, looked up by the LLM's web search.

    :param str sport: `boxing`, `MMA` or `combat sports`, as it should read in the prompt.
    :param str name: Fighter's name as typed in chat.
    :param str room_name: Room the command was sent from, whose persona answers.
    :param str user_name: User who triggered the command.
    :param str tz_name: IANA timezone dates should be reckoned in.

    :returns: Optional[str]
    """
    prompt = _FIGHTER_PROMPT.format(sport=sport, name=name.replace('"', "'"), **_clock(tz_name))
    return await ask_llm(prompt, user_name, room_name)


def _clock(tz_name: str) -> Dict[str, str]:
    """
    Today's date and a readable label for a timezone, for the prompts.

    :param str tz_name: IANA timezone.

    :returns: Dict[str, str]
    """
    now = datetime.now(ZoneInfo(tz_name))
    return {"today": now.strftime("%A %B %-d, %Y"), "tz_label": f"{tz_name} ({now.strftime('%Z')})"}
