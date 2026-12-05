"""Look up a TV show's next scheduled episode on TVmaze."""

from collections import OrderedDict
from html import escape
from time import monotonic
from typing import Any
from unicodedata import normalize

from aiohttp import ClientError
from http_client import get_http_session, request_timeout
from logger import LOGGER

from config import TVMAZE_API_BASE_URL

# Explicit aliases bypass provider search and are shared by all equivalent spellings.
_SHOW_ALIASES = {"bobsburgers": 107}
_CACHE_TTL_SECONDS = 300
_CACHE_MAXSIZE = 128
_TVMAZE_TIMEOUT = 4
_MAX_QUERY_LENGTH = 120
_CACHE: OrderedDict[tuple[str, tuple[tuple[str, str], ...]], tuple[float, Any]] = OrderedDict()
_USAGE = "Usage: !next &lt;show title&gt; (e.g. !next bobs burgers)."


def normalize_show_title(title: str) -> str:
    """Match titles independent of case, Unicode width, punctuation, or spacing."""
    return "".join(character for character in normalize("NFKC", title).casefold() if character.isalnum())


async def _tvmaze_json(path: str, **params: str) -> Any:
    """Fetch a TVmaze response through the shared session with a bounded process-local cache."""
    key = (path, tuple(params.items()))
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


def _episode_reply(show: dict, show_id: int) -> str:
    name = show.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("Missing TVmaze show name")
    title = escape(name)
    source = f"TVmaze: {_show_link(show_id)}"
    embedded = show.get("_embedded") or {}
    episode = embedded.get("nextepisode") if isinstance(embedded, dict) else None
    if episode is None:
        return f"<b>{title}</b>: No upcoming episode is scheduled. {source}"
    if not isinstance(episode, dict):
        raise ValueError("Expected a TVmaze episode object")
    episode_name = escape(str(episode.get("name") or "Title TBA"))
    season, number = episode.get("season"), episode.get("number")
    if isinstance(season, int) and isinstance(number, int):
        episode_name = f"S{season:02d}E{number:02d} · {episode_name}"
    airdate = escape(str(episode.get("airdate") or "Air date TBA"))
    outlet = show.get("network") or show.get("webChannel")
    provider = escape(str(outlet.get("name") or "")) if isinstance(outlet, dict) else ""
    schedule = f"{airdate} on {provider}" if provider else airdate
    return f"<b>{title}</b>: {episode_name} · {schedule}. {source}"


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
            candidates = _search_candidates(await _tvmaze_json("/search/shows", q=query))
            exact = [candidate for candidate in candidates if normalize_show_title(candidate["name"]) == title_key]
            if len(exact) == 1:
                show_id = exact[0]["id"]
            elif candidates:
                choices = " · ".join(_choice(candidate) for candidate in (exact or candidates)[:3])
                return f"Which show did you mean? {choices}"
            else:
                return f'No TVmaze match for "{escape(query)}". Try the full show title.'
        show = await _tvmaze_json(f"/shows/{show_id}", embed="nextepisode")
        if show is None:
            return f'No TVmaze match for "{escape(query)}". Try the full show title.'
        if not isinstance(show, dict):
            raise ValueError("Expected a TVmaze show object")
        return _episode_reply(show, show_id)
    except (ClientError, TimeoutError, ValueError) as error:
        LOGGER.warning("TVmaze next-episode lookup failed: {}", type(error).__name__)
        return "TVmaze is unavailable right now. Try again in a bit."
