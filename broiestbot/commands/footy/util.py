"""Helpers for footy commands."""

import asyncio
import time
from datetime import datetime, timedelta, tzinfo
from typing import (
    Any,
    Awaitable,
    Collection,
    Dict,
    Iterable,
    List,
    Literal,
    Optional,
    Pattern,
    Tuple,
    TypeVar,
    cast,
)

import pytz
from aiohttp import ClientError, ClientSession
from http_client import get_http_session
from logger import LOGGER
from pytz import BaseTzInfo

from broiestbot.data.shared_cache import cache_get, cache_set
from broiestbot.data.timezones import get_preferred_timezone
from config import (
    AFCON_CUP_ID,
    AFCON_QUALIFIERS_ID,
    CHATANGO_OBI_ROOM,
    CLUB_FRIENDLIES_LEAGUE_ID,
    CLUB_WORLD_CUP_LEAGUE_ID,
    CONCACAF_CHAMPIONS_LEAGUE_ID,
    CONCACAF_GOLD_CUP_ID,
    CONCACAF_NATIONS_LEAGUE_ID,
    COPA_DEL_REY,
    COUPE_DE_FRANCE_ID,
    ELITESERIEN_LEAGUE_ID,
    EPL_SUMMER_SERIES_LEAGUE_ID,
    EUROS_LEAGUE_ID,
    EUROS_QUALIFIERS_ID,
    FOOTY_HTTP_HEADERS,
    FOOTY_LEAGUE_MEMBER_FILTERS,
    FOOTY_LEAGUE_TEAM_FILTERS,
    FOOTY_LEAGUE_TEAMS_CACHE_TTL,
    FOOTY_LEAGUE_UNFILTERED_ROUNDS,
    FOOTY_MAX_CONCURRENT_REQUESTS,
    FOOTY_MAX_REQUESTS_PER_SECOND,
    FOOTY_RATE_LIMIT_RETRY_DELAY,
    FOOTY_TEAMS_ENDPOINT,
    FOOTY_YOUTH_FILTERED_LEAGUES,
    FOOTY_YOUTH_TEAM_REGEX,
    INT_FRIENDLIES_LEAGUE_ID,
    METRIC_SYSTEM_USERS,
    MLS_LEAGUE_ID,
    OBOS_LIGAEN_ID,
    TIMEZONE_UK,
    U20_ELITE_LEAGUE_ID,
    U20_WORLD_CUP_ID,
    UEFA_SUPER_CUP_ID,
    USL_LEAGUE_1_ID,
    USL_LEAGUE_2_ID,
    WC_QUALIFIERS_AFRICA_ID,
    WC_QUALIFIERS_CONCACAF_ID,
    WC_QUALIFIERS_EUROPE_ID,
    WC_QUALIFIERS_SOUTHAMERICA_ID,
    WEUROS_LEAGUE_ID,
    WOMENS_WORLD_CUP_ID,
    WORLD_CUP_ID,
)

# Clubs competing in a league, keyed by league ID -> `(expires_at, season, team IDs)`. Only a successful
# (non-empty) fetch is cached, and a failed refresh keeps serving the last roster fetched, since a
# roster a day (or a season) out of date beats filtering every fixture of a cup away.
_LEAGUE_TEAMS_CACHE: Dict[int, Tuple[float, int, List[int]]] = {}

T = TypeVar("T")


# Monotonic time before which the next paced footy request may not start. Shared by every
# command in the process; asyncio runs one coroutine at a time, so reading and advancing it with
# no `await` in between needs no lock (and so is safe across the test suite's many event loops).
_next_footy_request_at = 0.0


async def wait_for_footy_request_slot() -> None:
    """
    Wait until another API-Football request may start under `FOOTY_MAX_REQUESTS_PER_SECOND`.

    Slots are handed out in call order, `1 / FOOTY_MAX_REQUESTS_PER_SECOND` seconds apart, so a
    burst queues up behind the per-second limit instead of being refused by it.

    :returns: None
    """
    global _next_footy_request_at
    if FOOTY_MAX_REQUESTS_PER_SECOND <= 0:
        return
    now = time.monotonic()
    slot = max(now, _next_footy_request_at)
    _next_footy_request_at = slot + 1 / FOOTY_MAX_REQUESTS_PER_SECOND
    if slot > now:
        await asyncio.sleep(slot - now)


class FootyRequestLimiter(asyncio.Semaphore):
    """
    A semaphore which also paces: each acquire waits for a slot from `wait_for_footy_request_slot`.

    The semaphore caps requests in flight per command; the pacing caps requests started per second
    across the whole process. Both are needed: the cap alone let a command fire ~30 requests a
    second, well past API-Football's per-second limit.
    """

    async def acquire(self) -> Literal[True]:
        await super().acquire()
        try:
            await wait_for_footy_request_slot()
        except BaseException:
            self.release()
            raise
        return True


def footy_request_limiter() -> asyncio.Semaphore:
    """
    Build the limiter one footy command invocation shares across all of its API requests.

    :returns: FootyRequestLimiter sized by `FOOTY_MAX_CONCURRENT_REQUESTS` and paced by
        `FOOTY_MAX_REQUESTS_PER_SECOND`.
    """
    return FootyRequestLimiter(FOOTY_MAX_CONCURRENT_REQUESTS)


def footy_rate_limited(status: int, payload: Any) -> bool:
    """
    Tell whether an API-Football reply refused the request for rate limiting.

    RapidAPI's gateway answers with a 429. API-Sports itself answers 200 with an `errors` object
    naming `rateLimit` and an empty `response`, which is otherwise indistinguishable from "no
    fixtures".

    :param int status: HTTP status of the reply.
    :param Any payload: Decoded JSON body, if any.

    :returns: bool
    """
    if status == 429:
        return True
    errors = payload.get("errors") if isinstance(payload, dict) else None
    return isinstance(errors, dict) and "rateLimit" in errors


async def fetch_footy_response(
    session: ClientSession, endpoint: str, params: Dict[str, Any], headers: Dict[str, str], label: str
) -> Optional[List[dict]]:
    """
    GET an API-Football endpoint and return its `response` list, or None if the request failed.

    A failure is logged with its status & body instead of being returned as an empty list, so a
    refused request can't pass for "nothing live". One refused for rate limiting is retried once,
    after `FOOTY_RATE_LIMIT_RETRY_DELAY` and a fresh pacing slot. The caller passes in the session,
    so tests patching its own module's `get_http_session` still reach this.

    :param ClientSession session: Shared aiohttp session.
    :param str endpoint: API-Football endpoint URL.
    :param Dict[str, Any] params: Query parameters.
    :param Dict[str, str] headers: Request headers (API key & host).
    :param str label: What is being fetched, for log lines.

    :returns: Optional[List[dict]]
    """
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(FOOTY_RATE_LIMIT_RETRY_DELAY)
            await wait_for_footy_request_slot()
        async with session.get(endpoint, headers=headers, params=params) as resp:
            body = await resp.text()
            try:
                payload = await resp.json(content_type=None)
            except ValueError:
                payload = None
            status = resp.status
        if footy_rate_limited(status, payload):
            LOGGER.warning(f"Rate limited fetching {label} (attempt {attempt + 1}): {status} {body[:300]}")
            continue
        if status != 200 or not isinstance(payload, dict):
            LOGGER.warning(f"Failed to fetch {label}: {status} {body[:300]}")
            return None
        if payload.get("errors"):
            LOGGER.warning(f"API-Football refused {label}: {payload['errors']}")
            return None
        return cast(List[dict], payload.get("response") or [])
    return None


async def gather_limited(semaphore: asyncio.Semaphore, coros: Iterable[Awaitable[T]]) -> List[T]:
    """
    Await requests concurrently, at most `semaphore`'s capacity at a time, returning results in order.

    Create one semaphore per command invocation (from `FOOTY_MAX_CONCURRENT_REQUESTS`) and share it
    across every wave of that command's requests, so its leagues and fixtures together stay under
    the cap. Only wrap leaf requests with it, never a coroutine which itself waits on the same
    semaphore, or the two can deadlock. Exceptions propagate as with `asyncio.gather`.

    :param asyncio.Semaphore semaphore: Shared limit on concurrent requests.
    :param Iterable[Awaitable[T]] coros: Requests to run.

    :returns: List[T] — results in the order the requests were given.
    """

    async def limited(coro: Awaitable[T]) -> T:
        async with semaphore:
            return await coro

    return list(await asyncio.gather(*(limited(coro) for coro in coros)))


async def get_preferred_time_format(
    start_time: datetime, room: str, username: str, tz_name: Optional[str] = None
) -> Tuple[str, BaseTzInfo]:
    """
    Display fixture times depending on preferred timezone of requesting user/room.

    A user's preferred timezone is the same for every fixture in a single command, so callers
    which format fixtures in a loop should resolve it once with `get_preferred_timezone` and
    pass it as `tz_name`. Omitting it costs a database round trip per fixture.

    :param datetime start_time: Fixture start time/date defaulted to UTC time.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.
    :param Optional[str] tz_name: Already-resolved preferred timezone, looked up when omitted.

    :returns: Tuple[str, BaseTzInfo]
    """
    timezone_name = tz_name if tz_name else await get_preferred_timezone(room, username)
    if "America" in timezone_name:
        return (
            start_time.strftime("%b %d, %l:%M%p").replace("AM", "am").replace("PM", "pm"),
            pytz.timezone(timezone_name),
        )
    if "anon" not in username and timezone_name:
        return start_time.strftime("%b %d, %H:%M"), pytz.timezone(timezone_name)
    if room == CHATANGO_OBI_ROOM or username in METRIC_SYSTEM_USERS:
        return start_time.strftime("%b %d, %H:%M"), pytz.timezone(TIMEZONE_UK)
    return (
        start_time.strftime("%b %d, %l:%M%p").replace("AM", "am").replace("PM", "pm"),
        pytz.timezone(timezone_name),
    )


def get_current_day(room: str) -> datetime:
    """
    Get current date depending on Chatango room.

    :param room: Chatango room in which command was triggered.

    :returns: datetime
    """
    if room == CHATANGO_OBI_ROOM:
        return datetime.now(tz=pytz.timezone(TIMEZONE_UK))
    return datetime.now(pytz.timezone("America/New_York"))


def league_is_team_filtered(league_id: int) -> bool:
    """
    Determine whether a league only surfaces fixtures featuring specific clubs.

    :param int league_id: ID of footy league/cup.

    :returns: bool
    """
    return league_id in FOOTY_LEAGUE_TEAM_FILTERS or league_id in FOOTY_LEAGUE_MEMBER_FILTERS


async def fetch_league_team_ids(league_id: int) -> List[int]:
    """
    Fetch the IDs of every club competing in a given league this season, cached in-process.

    :param int league_id: ID of footy league to fetch clubs for.

    :returns: List[int]
    """
    season = get_season_year(league_id)
    cached = _LEAGUE_TEAMS_CACHE.get(league_id)
    if cached and cached[0] > time.monotonic() and cached[1] == season:
        return list(cached[2])
    shared_key = f"footy:league-teams:{league_id}:{season}"
    shared = await cache_get(shared_key)
    if shared is not None and shared[0]:
        team_ids = [int(team_id) for team_id in shared[0]]
        _LEAGUE_TEAMS_CACHE[league_id] = (time.monotonic() + shared[1], season, team_ids)
        return list(team_ids)
    team_ids = await request_league_team_ids(league_id, season)
    if team_ids:
        _LEAGUE_TEAMS_CACHE[league_id] = (time.monotonic() + FOOTY_LEAGUE_TEAMS_CACHE_TTL, season, team_ids)
        await cache_set(shared_key, team_ids, FOOTY_LEAGUE_TEAMS_CACHE_TTL)
        return list(team_ids)
    if cached:
        LOGGER.warning(f"Couldn't refresh clubs of league {league_id}; serving the {cached[1]} roster")
        return list(cached[2])
    return []


async def request_league_team_ids(league_id: int, season: int) -> List[int]:
    """
    Request the IDs of every club competing in a given league & season from the API.

    :param int league_id: ID of footy league to fetch clubs for.
    :param int season: Season year to fetch clubs for.

    :returns: List[int]
    """
    try:
        params = {"league": league_id, "season": season}
        session = await get_http_session()
        await wait_for_footy_request_slot()
        async with session.get(FOOTY_TEAMS_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            teams = (await resp.json(content_type=None)).get("response")
        if not teams:
            return []
        return [team["team"]["id"] for team in teams if (team.get("team") or {}).get("id")]
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching teams for league {league_id}: {e}")
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching teams for league {league_id}: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching teams for league {league_id}: {e}")
    return []


async def league_filter_team_ids(league_id: int) -> Optional[List[int]]:
    """
    Resolve the clubs a league's fixtures must feature to be surfaced.

    A cup filtered to another league's members can also list fixed clubs in `FOOTY_LEAGUE_TEAM_FILTERS`
    (ie: non-league Macclesfield in the FA Cup); its ties are kept for either.

    :param int league_id: ID of footy league/cup.

    :returns: Optional[List[int]] — `None` when the league is unfiltered; empty when its clubs couldn't be fetched.
    """
    team_ids = FOOTY_LEAGUE_TEAM_FILTERS.get(league_id)
    member_league_id = FOOTY_LEAGUE_MEMBER_FILTERS.get(league_id)
    if member_league_id is None:
        return list(team_ids) if team_ids is not None else None
    return await fetch_league_team_ids(member_league_id) + list(team_ids or [])


def fixture_features_team(fixture: dict, team_ids: Collection[int]) -> bool:
    """
    Determine whether either side of a fixture is a club we care about.

    :param dict fixture: Single fixture's data.
    :param Collection[int] team_ids: IDs of clubs worth surfacing a fixture for.

    :returns: bool
    """
    teams = fixture.get("teams") or {}
    home_team_id = (teams.get("home") or {}).get("id")
    away_team_id = (teams.get("away") or {}).get("id")
    return home_team_id in team_ids or away_team_id in team_ids


def fixture_in_round(fixture: dict, round_pattern: Optional[Pattern[str]]) -> bool:
    """
    Determine whether a fixture belongs to a round matching a pattern, ie: a promotion playoff.

    :param dict fixture: Single fixture's data.
    :param Optional[Pattern[str]] round_pattern: Pattern searched against the fixture's `league.round`.

    :returns: bool
    """
    if round_pattern is None:
        return False
    return bool(round_pattern.search((fixture.get("league") or {}).get("round") or ""))


def fixture_features_youth_team(fixture: dict) -> bool:
    """
    Determine whether either side of a fixture is a youth team, ie: `England U17`.

    :param dict fixture: Single fixture's data.

    :returns: bool
    """
    teams = fixture.get("teams") or {}
    return any(FOOTY_YOUTH_TEAM_REGEX.search((teams.get(side) or {}).get("name") or "") for side in ("home", "away"))


async def filter_league_fixtures(fixtures: Optional[List[dict]], league_id: int) -> Optional[List[dict]]:
    """
    Discard fixtures of a league which aren't worth surfacing.

    Some leagues are only interesting for a handful of clubs: club friendlies span every
    club on earth, and the Primeira Liga is only followed for Benfica. Fixtures of a league
    listed in `FOOTY_LEAGUE_TEAM_FILTERS` are kept only when either side is one of that
    league's clubs, and fixtures of a cup listed in `FOOTY_LEAGUE_MEMBER_FILTERS` only when
    either side currently plays in that cup's league (ie: FA Cup ties featuring an EPL club).
    A team-filtered league can also exempt whole rounds (`FOOTY_LEAGUE_UNFILTERED_ROUNDS`), so
    the Championship playoffs surface regardless of who reaches them. Friendlies
    (`FOOTY_YOUTH_FILTERED_LEAGUES`) additionally drop any fixture involving a youth team.
    Fixtures of any other league pass through untouched.

    :param Optional[List[dict]] fixtures: Fixtures fetched for a single league/cup.
    :param int league_id: ID of footy league/cup the fixtures belong to.

    :returns: Optional[List[dict]]
    """
    if not fixtures:
        return fixtures
    if league_id in FOOTY_YOUTH_FILTERED_LEAGUES:
        fixtures = [fixture for fixture in fixtures if not fixture_features_youth_team(fixture)]
    team_ids = await league_filter_team_ids(league_id)
    if team_ids is None:
        return fixtures
    if not team_ids:
        LOGGER.warning(f"Couldn't resolve the clubs league {league_id} is filtered for; discarding its fixtures")
    unfiltered_rounds = FOOTY_LEAGUE_UNFILTERED_ROUNDS.get(league_id)
    return [
        fixture
        for fixture in fixtures
        if fixture_features_team(fixture, team_ids) or fixture_in_round(fixture, unfiltered_rounds)
    ]


def abbreviate_team_name(team_name: str) -> str:
    """
    Abbreviate long team names to make schedules readable.

    :param str team_name: Full team name.

    :returns: str
    """
    return (
        team_name.replace("New England", "NE")
        .replace("Paris Saint Germain", "PSG")
        .replace("Manchester United", "Manu")
        .replace("Manchester City", "Man City")
        .replace("Liverpool", "LFC")
        .replace("Philadelphia", "Philly")
        .replace("Borussia Dortmund", "Dortmund")
        .replace("Nottingham Forest", "Nottingham")
        .replace("Club Brugge KV", "Club Brugge")
        .replace("PSV Eindhoven", "PSV")
        .replace("Olympiakos Piraeus", "Olympiakos")
        .replace("Sheriff Tiraspol", "Sheriff")
        .replace("Red Bull Salzburg", "RB Salzburg")
        .replace("Vikingur Reykjavik", "Reykjavik")
        .replace("Malmo FF", "Malmo")
        .replace("New England", "NE")
        .replace("Los Angeles FC", "LAFC")
        .replace("Los Angeles", "LA")
        .replace("New York City FC", "NYCFC")
        .replace("New York", "NY")
        .replace("Orlando City SC", "Orlando City")
        .replace("1. FC Heidenheim", "Heidenheim")
        .replace("SV Elversberg", "Elversberg")
    )


def check_fixture_start_date(fixture_start_date: datetime, tz: tzinfo, display_date: str) -> str:
    """
    Simplify fixture date if fixture occurs `Today` or `Tomorrow`.'

    :param datetime fixture_start_date: Datetime of fixture start time.
    :param tzinfo tz: Timezone of fixture start time.
    :param str display_date: Fallback string of fixture start time.

    :returns: str
    """
    if fixture_start_date.date() == datetime.date(datetime.now(tz)):
        return f"<b>Today</b>, {display_date.split(', ')[1]}"
    if fixture_start_date.date() == datetime.date(datetime.now(tz)) + timedelta(days=1):
        return f"Tomorrow, {display_date.split(', ')[1]}"
    return display_date


async def add_upcoming_fixture(
    fixture: dict, date: datetime, room: str, username: str, tz_name: Optional[str] = None
) -> str:
    """
    Construct upcoming fixture match-up.

    :param dict fixture: Scheduled fixture data.
    :param datetime date: Fixture start time/date displayed in preferred timezone.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.
    :param Optional[str] tz_name: Already-resolved preferred timezone of the requesting user.

    :returns: str
    """
    home_team = abbreviate_team_name(fixture["teams"]["home"]["name"])
    away_team = abbreviate_team_name(fixture["teams"]["away"]["name"])
    display_date, tz = await get_preferred_time_format(date, room, username, tz_name)
    display_date = check_fixture_start_date(date, tz, display_date)
    matchup = f"{away_team} @ {home_team}"
    return f"{matchup:<30} | <i>{display_date}</i>\n"


def get_season_year(league_id: int) -> int:
    """
    Determine `season` year — based on month for domestic leagues, or year for international leagues.

    :param int league_id: ID of league to determine season year for.

    :returns: int
    """
    current_year = datetime.now().year
    current_month = datetime.now().month
    # Exception for leagues that have a nonsensical `season` year: the Summer Series
    # labels each edition with the previous calendar year (`season` 2025 is played in
    # July 2026), so requesting the current year returns no fixtures.
    if league_id == EPL_SUMMER_SERIES_LEAGUE_ID:
        return current_year - 1
    # Leagues which have a season year that is the same as the current year.
    if league_id in (
        MLS_LEAGUE_ID,
        CONCACAF_CHAMPIONS_LEAGUE_ID,
        CONCACAF_GOLD_CUP_ID,
        COPA_DEL_REY,
        COUPE_DE_FRANCE_ID,
        WC_QUALIFIERS_CONCACAF_ID,
        WC_QUALIFIERS_EUROPE_ID,
        WC_QUALIFIERS_SOUTHAMERICA_ID,
        WC_QUALIFIERS_AFRICA_ID,
        AFCON_CUP_ID,
        AFCON_QUALIFIERS_ID,
        EUROS_LEAGUE_ID,
        EUROS_QUALIFIERS_ID,
        U20_WORLD_CUP_ID,
        WOMENS_WORLD_CUP_ID,
        CLUB_FRIENDLIES_LEAGUE_ID,
        INT_FRIENDLIES_LEAGUE_ID,
        USL_LEAGUE_1_ID,
        USL_LEAGUE_2_ID,
        UEFA_SUPER_CUP_ID,
        U20_ELITE_LEAGUE_ID,
        CONCACAF_NATIONS_LEAGUE_ID,
        OBOS_LIGAEN_ID,
        ELITESERIEN_LEAGUE_ID,
        CLUB_WORLD_CUP_LEAGUE_ID,
        WEUROS_LEAGUE_ID,
        WORLD_CUP_ID,
    ):
        return current_year
    # Exception for leagues that have a nonsensical `season` year.
    # if league_id == CONCACAF_NATIONS_LEAGUE_ID:
    # return current_year - 1
    # Domestic leagues that begin in the summer and end in the spring.
    if current_month >= 8:
        return current_year
    if current_month <= 6:
        return current_year - 1
    return current_year
