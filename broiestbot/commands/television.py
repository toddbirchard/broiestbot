"""Look up a TV show's next scheduled episode on TVmaze."""

from collections import OrderedDict
from datetime import date, datetime
from html import escape
from time import monotonic
from typing import Any
from unicodedata import normalize

from aiohttp import ClientError
from http_client import get_http_session, request_timeout
from logger import LOGGER

from config import TIMEZONE_US_EASTERN, TVMAZE_API_BASE_URL

# Explicit aliases bypass provider search and are shared by all equivalent spellings.
_SHOW_ALIASES = {"bobsburgers": 107}
_CACHE_TTL_SECONDS = 300
_CACHE_MAXSIZE = 128
_TVMAZE_TIMEOUT = 4
_MAX_QUERY_LENGTH = 120
_CACHE: OrderedDict[tuple[str, tuple[tuple[str, str], ...]], tuple[float, Any]] = OrderedDict()
_USAGE = "Usage: !next &lt;show title&gt; (e.g. !next bobs burgers)."
_SHOW_PARAMS = (("embed[]", "nextepisode"), ("embed[]", "previousepisode"))


def normalize_show_title(title: str) -> str:
    """Match titles independent of case, Unicode width, punctuation, or spacing."""
    return "".join(character for character in normalize("NFKC", title).casefold() if character.isalnum())


async def _tvmaze_json(path: str, params: tuple[tuple[str, str], ...] = ()) -> Any:
    """
    Fetch a TVmaze response through the shared session with a bounded process-local cache.

    :param path: API path, e.g. `/shows/107`.
    :param params: Query pairs; a sequence rather than a dict so a key like `embed[]` can repeat.
    :returns: The decoded JSON body, or `None` on a 404.
    """
    key = (path, params)
    cached = _CACHE.pop(key, None)
    if cached and cached[0] > monotonic():
        _CACHE[key] = cached
        return cached[1]

    session = await get_http_session()
    async with session.get(
        f"{TVMAZE_API_BASE_URL}{path}",
        params=params,
        timeout=request_timeout(_TVMAZE_TIMEOUT),
        headers={"User-Agent": "BroiestBot/1.0 (https://github.com/toddbirchard/broiestbot)"},
    ) as response:
        if response.status == 404:
            return None
        response.raise_for_status()
        payload = await response.json(content_type=None)
    _CACHE[key] = (monotonic() + _CACHE_TTL_SECONDS, payload)
    if len(_CACHE) > _CACHE_MAXSIZE:
        _CACHE.popitem(last=False)
    return payload


def _choice(show: dict) -> str:
    name = escape(show["name"])
    premiered = show.get("premiered")
    year = f" ({escape(premiered[:4])})" if isinstance(premiered, str) and premiered[:4].isdigit() else ""
    return f"{name}{year}: !next #{show['id']}"


def _search_candidates(payload: Any) -> list[dict]:
    if not isinstance(payload, list):
        raise ValueError("Expected a TVmaze search result list")
    candidates = {}
    for row in payload:
        show = row.get("show") if isinstance(row, dict) else None
        if isinstance(show, dict) and type(show.get("id")) is int and isinstance(show.get("name"), str):
            candidates.setdefault(show["id"], show)
    return list(candidates.values())


def _show_link(show_id: int) -> str:
    return f"https://www.tvmaze.com/shows/{show_id}"


def _embedded_episode(show: dict, key: str) -> dict | None:
    embedded = show.get("_embedded") or {}
    episode = embedded.get(key) if isinstance(embedded, dict) else None
    if episode is not None and not isinstance(episode, dict):
        raise ValueError("Expected a TVmaze episode object")
    return episode


def _episode_label(episode: dict) -> str:
    """`S16E05 · Title`, or just the title for a special with no episode number."""
    episode_name = escape(str(episode.get("name") or "Title TBA"))
    season, number = episode.get("season"), episode.get("number")
    if isinstance(season, int) and isinstance(number, int):
        return f"S{season:02d}E{number:02d} · {episode_name}"
    return episode_name


def _parse_airdate(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _upcoming_air_time(episode: dict) -> str:
    """
    When the next episode airs, in US Eastern time.

    TVmaze fills `airstamp` even when it has no `airtime`, with a placeholder (midnight UTC for
    streaming drops) that would render as the previous evening in Eastern time. A time is only
    shown when `airtime` is set; otherwise the bare `airdate` is used, unconverted.

    :param episode: A TVmaze episode object.
    :returns: e.g. `Sun Jan 10, 8:00 PM ET`, `Sun Jan 10`, or `Air date TBA`.
    """
    if episode.get("airtime") and isinstance(episode.get("airstamp"), str):
        try:
            aired = datetime.fromisoformat(episode["airstamp"]).astimezone(TIMEZONE_US_EASTERN)
        except ValueError:
            aired = None
        if aired is not None:
            return f"{aired:%a %b} {aired.day}, {aired.hour % 12 or 12}:{aired:%M %p} ET"
    airdate = _parse_airdate(episode.get("airdate"))
    return f"{airdate:%a %b} {airdate.day}" if airdate else "Air date TBA"


def _last_aired(episode: dict | None) -> str:
    """`Last aired: S06E22 · Title (Jun 25, 2001)`, or empty when TVmaze has no previous episode."""
    if episode is None:
        return ""
    airdate = _parse_airdate(episode.get("airdate"))
    when = f" ({airdate:%b} {airdate.day}, {airdate.year})" if airdate else ""
    return f" Last aired: {_episode_label(episode)}{when}."


def _no_upcoming_episode(show: dict) -> str:
    """Explain a missing next episode according to the show's TVmaze `status`."""
    status = show.get("status")
    previous = _last_aired(_embedded_episode(show, "previousepisode"))
    if status == "Ended":
        ended = _parse_airdate(show.get("ended"))
        return f"Ended{f' in {ended.year}' if ended else ''}, no new episodes (TVmaze doesn't list re-runs).{previous}"
    if status == "Running":
        return f"No next episode announced yet.{previous}"
    if status == "To Be Determined":
        return f"Not renewed or cancelled yet, no episodes scheduled.{previous}"
    if status == "In Development":
        return "In development, no episodes scheduled yet."
    return f"No upcoming episode is scheduled.{previous}"


def _episode_reply(show: dict, show_id: int) -> str:
    name = show.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("Missing TVmaze show name")
    title = escape(name)
    source = f"TVmaze: {_show_link(show_id)}"
    episode = _embedded_episode(show, "nextepisode")
    if episode is None:
        return f"<b>{title}</b>: {_no_upcoming_episode(show)} {source}"
    outlet = show.get("network") or show.get("webChannel")
    provider = escape(str(outlet.get("name") or "")) if isinstance(outlet, dict) else ""
    when = _upcoming_air_time(episode)
    schedule = f"{when} on {provider}" if provider else when
    return f"<b>{title}</b>: {_episode_label(episode)} · {schedule}. {source}"


async def next_tv_episode(raw_title: str | None) -> str:
    """
    Resolve a show and report its next episode, or offer explicit IDs when uncertain.

    :param raw_title: A show title or a TVmaze ID prefixed with `#`.
    :returns: A short HTML message for Chatango.
    """
    query = " ".join((raw_title or "").split())
    if not query or len(query) > _MAX_QUERY_LENGTH:
        return _USAGE
    title_key = normalize_show_title(query)
    if not title_key:
        return _USAGE

    show_id = _SHOW_ALIASES.get(title_key)
    if query.startswith("#"):
        identifier = query[1:]
        if not (1 <= len(identifier) <= 9 and identifier.isascii() and identifier.isdecimal() and int(identifier)):
            return _USAGE
        show_id = int(identifier)

    try:
        if show_id is None:
            candidates = _search_candidates(await _tvmaze_json("/search/shows", (("q", query),)))
            exact = [candidate for candidate in candidates if normalize_show_title(candidate["name"]) == title_key]
            if len(exact) == 1:
                show_id = exact[0]["id"]
            elif candidates:
                choices = " · ".join(_choice(candidate) for candidate in (exact or candidates)[:3])
                return f"Which show did you mean? {choices}"
            else:
                return f'No TVmaze match for "{escape(query)}". Try the full show title.'
        show = await _tvmaze_json(f"/shows/{show_id}", _SHOW_PARAMS)
        if show is None:
            return f'No TVmaze match for "{escape(query)}". Try the full show title.'
        if not isinstance(show, dict):
            raise ValueError("Expected a TVmaze show object")
        return _episode_reply(show, show_id)
    except (ClientError, TimeoutError, ValueError) as error:
        LOGGER.warning("TVmaze next-episode lookup failed: {}", type(error).__name__)
        return "TVmaze is unavailable right now. Try again in a bit."
