"""Fetch scheduled fixtures across leagues."""

from datetime import datetime, timedelta
from typing import List, Optional, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from broiestbot.data.timezones import get_preferred_timezone
from config import (
    FOOTY_FIXTURES_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_LEAGUES,
)

from .util import (
    abbreviate_team_name,
    check_fixture_start_date,
    filter_league_fixtures,
    get_preferred_time_format,
    get_season_year,
    league_is_team_filtered,
)

# Number of days ahead for which upcoming fixtures are displayed.
UPCOMING_FIXTURE_WINDOW_DAYS = 8


async def footy_upcoming_fixtures(room: str, username: str) -> str:
    """
    Fetch upcoming fixtures within 1 week for in order of priority.

    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.

    :returns: str
    """
    upcoming_fixtures = "\n\n\n"
    tz_name = await get_preferred_timezone(room, username)
    i = 0
    for league_name, league_id in FOOTY_LEAGUES.items():
        league_fixtures = await footy_upcoming_fixtures_per_league(league_name, league_id, room, username, tz_name)
        if league_fixtures is not None and i < 10:
            i += 1
            upcoming_fixtures += emojize(f"<b>{league_name}</b>\n", language="en")
            upcoming_fixtures += league_fixtures + "\n"
    if upcoming_fixtures != "\n\n\n":
        return upcoming_fixtures
    return emojize(":warning: Couldn't find any upcoming fixtures :warning:", language="en")


async def footy_all_upcoming_fixtures(room: str, username: str) -> str:
    """
    Fetch upcoming fixtures within 1 week for ALL leagues.

    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.

    :returns: str
    """
    upcoming_fixtures = "\n\n\n"
    tz_name = await get_preferred_timezone(room, username)
    for league_name, league_id in FOOTY_LEAGUES.items():
        league_fixtures = await footy_upcoming_fixtures_per_league(league_name, league_id, room, username, tz_name)
        if league_fixtures is not None:
            upcoming_fixtures += emojize(f"<b>{league_name}</b>\n", language="en")
            upcoming_fixtures += league_fixtures + "\n"
    if upcoming_fixtures != "\n\n\n":
        return upcoming_fixtures
    return emojize(":warning: Couldn't find upcoming fixtures for the next week :warning:", language="en")


async def footy_upcoming_fixtures_per_league(
    league_name, league_id: int, room: str, username: str, tz_name: str
) -> Optional[str]:
    """
    Get this week's upcoming fixtures for a given league or tournament.

    :param str league_name: Name of the league/cup.
    :param int league_id: ID of footy league/cup.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.
    :param str timezone_name: Name of user's preferred timezone (ie: `America/New_York`).

    :returns: Optional[str]
    """
    try:
        upcoming_fixtures = ""
        fixtures = await upcoming_fixture_fetcher(league_name, league_id, tz_name)
        if fixtures is not None:
            for fixture in fixtures:
                fixture_date = datetime.strptime(fixture["fixture"]["date"], "%Y-%m-%dT%H:%M:%S%z")
                if fixture_date.date() <= datetime.now().date() + timedelta(days=UPCOMING_FIXTURE_WINDOW_DAYS):
                    upcoming_fixture = await add_upcoming_fixture(fixture, fixture_date, room, username, tz_name)
                    if upcoming_fixture:
                        upcoming_fixtures += upcoming_fixture
            # Avoid rendering a bare league header when every fixture was filtered out.
            if upcoming_fixtures:
                return upcoming_fixtures
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def upcoming_fixture_fetcher(league_name: str, league_id: int, tz_name: str) -> Optional[List[dict]]:
    """
    Fetch 8 upcoming fixtures for each top league, or 3 for each lower league.

    :param str league_name: Name of the league/cup.
    :param int league_id: ID of footy league/cup.
    :param str timezone_name: User's preferred timezone (ie: `America/New_York`).

    :returns: Optional[List[dict]]
    """
    try:
        if league_is_team_filtered(league_id):
            fixtures = await fetch_upcoming_fixtures_by_date_range(league_id, tz_name)
            return await filter_league_fixtures(fixtures, league_id)
        params = {
            "next": (
                8
                if "EPL" in league_name
                or "UCL" in league_name
                or "UEFA" in league_name
                or "CARABOU" in league_name
                or "FA CUP" in league_name
                or "WORLD CUP" in league_name
                else 3
            ),
            "league": league_id,
            "status": "NS-1H-2H",
            "timezone": tz_name,
        }
        return await fetch_upcoming_fixtures_by_league(params)
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def fetch_upcoming_fixtures_by_date_range(league_id: int, tz_name: str) -> Optional[List[dict]]:
    """
    Fetch every fixture a team-filtered league has scheduled within the upcoming fixture window.

    Only a handful of a team-filtered league's fixtures are ever displayed, so the `next`
    parameter would truncate the response long before the clubs we care about appear in it:
    hundreds of clubs worldwide play friendlies, and Benfica feature in one Primeira Liga
    fixture per matchday. Requesting the full date range instead ensures fixtures belonging
    to `FOOTY_LEAGUE_TEAM_FILTERS` survive to be filtered for.

    :param int league_id: ID of footy league/cup.
    :param str tz_name: User's preferred timezone (ie: `America/New_York`).

    :returns: Optional[List[dict]]
    """
    today = datetime.now()
    params = {
        "league": league_id,
        "season": get_season_year(league_id),
        "from": today.strftime("%Y-%m-%d"),
        "to": (today + timedelta(days=UPCOMING_FIXTURE_WINDOW_DAYS)).strftime("%Y-%m-%d"),
        "status": "NS-1H-2H",
        "timezone": tz_name,
    }
    return await fetch_upcoming_fixtures_by_league(params)


async def fetch_upcoming_fixtures_by_league(params: dict) -> Optional[List[dict]]:
    """
    Fetches upcoming fixtures for a single league.

    :param dict params: Request parameters for fetching fixtures for a given league or cup.py

    :returns: Optional[List[dict]]
    """
    try:
        session = await get_http_session()
        async with session.get(FOOTY_FIXTURES_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            if resp.status == 200:
                fixtures = await resp.json(content_type=None)
                return cast(Optional[List[dict]], fixtures.get("response"))
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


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
    return f"{matchup:<40} | <i>{display_date}</i>\n"
