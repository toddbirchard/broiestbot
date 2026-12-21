"""Fetch scheduled fixtures across leagues for today only."""

from datetime import datetime
from typing import List, Optional

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from broiestbot.data.timezones import get_preferred_timezone
from config import FOOTY_FIXTURES_ENDPOINT, FOOTY_HTTP_HEADERS, FOOTY_LEAGUES

from .util import (
    abbreviate_team_name,
    check_fixture_start_date,
    fetch_footy_response,
    filter_league_fixtures,
    footy_request_limiter,
    gather_limited,
    get_current_day,
    get_preferred_time_format,
    get_season_year,
)


async def today_upcoming_fixtures(room: str, username: str) -> str:
    """
    Fetch fixtures scheduled to occur today.

    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.

    :returns: str
    """
    upcoming_fixtures = "\n\n\n\n"
    tz_name = await get_preferred_timezone(room, username)
    results = await gather_limited(
        footy_request_limiter(),
        (today_upcoming_fixtures_per_league(name, key, room, username, tz_name) for name, key in FOOTY_LEAGUES.items()),
    )
    for league_fixtures in results:
        if league_fixtures is not None:
            upcoming_fixtures += f"{league_fixtures}\n"
    if upcoming_fixtures != "\n\n\n\n":
        return upcoming_fixtures
    return emojize(
        ":soccer_ball: :cross_mark: sry no fixtures today :( :cross_mark: :soccer_ball:",
        language="en",
    )


async def today_upcoming_fixtures_per_league(
    league_name: str, league_id: int, room: str, username: str, tz_name: str
) -> Optional[str]:
    """
    Get this week's upcoming fixtures for a given league or tournament.

    :param str league_name: Name of footy league/cup.
    :param int league_id: ID of footy league/cup.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.

    :returns: Optional[str]
    """
    try:
        league_upcoming_fixtures = ""
        fixtures = await fetch_today_fixtures_by_league(league_id, room, tz_name)
        if fixtures:
            for i, fixture in enumerate(fixtures):
                fixture_start_time = datetime.strptime(fixture["fixture"]["date"], "%Y-%m-%dT%H:%M:%S%z")
                if i == 0:
                    league_upcoming_fixtures += emojize(f"<b>{league_name}</b>\n", language="en")
                if i <= 5:
                    league_upcoming_fixtures += await parse_upcoming_fixture(
                        fixture, fixture_start_time, room, username, tz_name
                    )
            return league_upcoming_fixtures
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching footy fixtures: {e}")
    except ValueError as e:
        LOGGER.error(f"ValueError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def fetch_today_fixtures_by_league(league_id: int, room: str, tz_name: str) -> Optional[List[dict]]:
    """
    Fetch all upcoming fixtures for the current date.

    :param int league_id: ID of footy league/cup.
    :param str room: Chatango room in which command was triggered.
    :param str timezone_name: Name of user's preferred timezone (ie: `America/New_York`).

    :returns: Optional[List[dict]]
    """
    try:
        today = get_current_day(room)
        params: dict[str, str | int] = {
            "date": today.strftime("%Y-%m-%d"),
            "league": league_id,
            "season": get_season_year(league_id),
            "timezone": tz_name,
        }
        session = await get_http_session()
        fixtures = await fetch_footy_response(
            session, FOOTY_FIXTURES_ENDPOINT, params, FOOTY_HTTP_HEADERS, "today's fixtures"
        )
        return await filter_league_fixtures(fixtures, league_id)
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching footy fixtures: {e}")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def parse_upcoming_fixture(
    fixture: dict, fixture_start_time: datetime, room: str, username: str, tz_name: Optional[str] = None
) -> str:
    """
    Construct upcoming fixture match-up.

    :param dict fixture: Scheduled fixture data.
    :param datetime fixture_start_time: Fixture start time/date displayed in preferred timezone.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.
    :param Optional[str] tz_name: Already-resolved preferred timezone of the requesting user.

    :returns: str
    """
    home_team = abbreviate_team_name(fixture["teams"]["home"]["name"])
    away_team = abbreviate_team_name(fixture["teams"]["away"]["name"])
    display_date, tz = await get_preferred_time_format(fixture_start_time, room, username, tz_name)
    display_date = check_fixture_start_date(fixture_start_time, tz, display_date)
    display_date = display_date.replace("<b>Today</b>, ", "")
    matchup = f"{away_team} @ {home_team}"
    return f"{matchup:<30} | <i><b>{display_date}</b></i>\n"
