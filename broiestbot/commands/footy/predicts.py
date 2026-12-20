"""NMatch predictions for fixtures occurring today."""

from datetime import datetime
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
    FOOTY_ODDS_ENDPOINT_2,
)

from .util import (
    abbreviate_team_name,
    filter_league_fixtures,
    footy_request_limiter,
    gather_limited,
    get_current_day,
    get_season_year,
)


async def footy_today_fixtures_odds(room: str, username: str) -> Optional[str]:
    """
    Fetch odds for fixtures being played today.

    :param str room: Chatango room which triggered the command.
    :param str username: Chatango user who triggered the command.

    :returns: Optional[str]
    """
    try:
        today_fixtures_odds = "\n\n\n"
        tz_name = await get_preferred_timezone(room, username)
        limiter = footy_request_limiter()
        # Every league's fixtures in one concurrent wave. Only the first five leagues with fixtures
        # are ever shown, so odds are fetched for just those, in a second wave (the sequential loop
        # used to fetch odds for every league with fixtures, then discard all but five).
        leagues = list(FOOTY_LEAGUES.items())
        fixtures_by_league = await gather_limited(
            limiter, (fetch_today_fixtures_by_league(league_id, room, tz_name) for _, league_id in leagues)
        )
        shown_leagues = [
            (league_name, league_id, league_fixtures)
            for (league_name, league_id), league_fixtures in zip(leagues, fixtures_by_league)
            if league_fixtures
        ][:5]
        odds_by_league = await gather_limited(
            limiter,
            (fetch_today_fixture_odds_by_league(league_id, room, tz_name) for _, league_id, _ in shown_leagues),
        )
        for i, ((league_name, _, league_fixtures), league_fixture_odds) in enumerate(
            zip(shown_leagues, odds_by_league)
        ):
            if league_fixture_odds is not None:
                fixture_odds = parse_fixture_odds(league_name, league_fixtures, league_fixture_odds, room, username)
                if fixture_odds:
                    if i > 0:
                        today_fixtures_odds += "---------------\n\n"
                    today_fixtures_odds += f"{fixture_odds}\n"
        if today_fixtures_odds != "\n\n\n":
            return today_fixtures_odds
        return emojize(
            ":soccer_ball: :cross_mark: sry no fixtures today :( :cross_mark: :soccer_ball:",
            language="en",
        )
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching today's footy predicts: {e}")
        return emojize(":yellow_square: trash API couldnt find footy odds smdh :yellow_square:", language="en")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching today's footy predicts: {e}")
        return emojize(":yellow_square: trash API couldnt find footy odds smdh :yellow_square:", language="en")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching today's footy predicts: {e}")
        return emojize(":yellow_square: trash API couldnt find footy odds smdh :yellow_square:", language="en")


async def fetch_today_fixtures_by_league(league_id: int, room: str, tz_name: str) -> Optional[List[dict]]:
    """
    Fetch all upcoming fixtures for the current date.

    :param int league_id: ID of footy league/cup.
    :param str room: Chatango room in which command was triggered.
    :param str tz_name: Name of user who triggered the command.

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
        async with session.get(FOOTY_FIXTURES_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            fixtures = await resp.json(content_type=None)
            return await filter_league_fixtures(fixtures.get("response"), league_id)
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching footy fixtures: {e}")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def fetch_today_fixture_odds_by_league(league_id: int, room: str, tz_name: str) -> Optional[List[dict]]:
    """
    Get all fixtures scheduled for today's date.

    :param int league_id: ID of footy league/cup.
    :param str room: Chatango room in which command was triggered.
    :param str tz_name:

    :returns: Optional[List[dict]]
    """
    try:
        today = get_current_day(room)
        params: dict[str, str | int] = {
            "date": today.strftime("%Y-%m-%d"),
            "league": league_id,
            "season": get_season_year(league_id),
            "bookmaker": 8,
            "bet": 1,
            "timezone": tz_name,
        }
        session = await get_http_session()
        async with session.get(FOOTY_ODDS_ENDPOINT_2, params=params, headers=FOOTY_HTTP_HEADERS) as resp:
            odds = await resp.json(content_type=None)
            return cast(Optional[List[dict]], odds.get("response"))
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching today's footy fixtures: {e}")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching today's footy fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching today's footy fixtures: {e}")
    return None


def map_odds_by_fixture_id(fixtures_odds: List[dict]) -> dict:
    """
    Build a lookup of Match Winner odds keyed by fixture ID.

    The fixtures and odds endpoints are separate API calls whose responses are not
    guaranteed to be ordered identically, so odds must be matched to a fixture by ID
    rather than by list position.

    :param List[dict] fixtures_odds: Raw JSON response of today's fixtures' odds.

    :returns: dict
    """
    odds_by_fixture_id = {}
    for odds_entry in fixtures_odds:
        fixture_id = odds_entry.get("fixture", {}).get("id")
        bookmakers = odds_entry.get("bookmakers")
        if fixture_id is None or not bookmakers:
            continue
        bets = bookmakers[0].get("bets")
        if not bets:
            continue
        odds_by_fixture_id[fixture_id] = bets[0].get("values", [])
    return odds_by_fixture_id


def get_outcome_odds(values: List[dict], outcome: str) -> str:
    """
    Look up the odds for a single match outcome by its name.

    API-Football does not guarantee the ordering of the `values` array, so outcomes
    must be matched on the `value` field ("Home"/"Draw"/"Away") rather than by index;
    otherwise home and away odds can be silently swapped.

    :param List[dict] values: List of outcome/odd pairs for a fixture.
    :param str outcome: Name of the outcome to look up ("Home", "Draw", or "Away").

    :returns: str
    """
    return next((value["odd"] for value in values if value.get("value") == outcome), "N/A")


def parse_fixture_odds(
    league_name: str, fixtures: List[dict], fixtures_odds: List[dict], room: str, username: str
) -> Optional[str]:
    """
    Parse fixture details and odds.

    :param int league_name: Name of the footy league/cup.
    :param List[dict] fixtures: Raw JSON response of today's fixtures.
    :param List[dict] fixtures_odds: Raw JSON response of today's fixtures' odds.
    :param str room: Chatango room in which command was triggered.
    :param str username: Name of user who triggered the command.

    :returns: str
    """
    try:
        odds_by_fixture_id = map_odds_by_fixture_id(fixtures_odds)
        fixtures_odds_response = f"<b>{league_name}</b>\n"
        for i, fixture in enumerate(fixtures):
            values = odds_by_fixture_id.get(fixture["fixture"]["id"])
            if values and i < 7:
                fixture_start_time = datetime.strptime(fixture["fixture"]["date"], "%Y-%m-%dT%H:%M:%S%z").time()
                home_team = abbreviate_team_name(fixture["teams"]["home"]["name"])
                away_team = abbreviate_team_name(fixture["teams"]["away"]["name"])
                home_odds = get_outcome_odds(values, "Home")
                draw_odds = get_outcome_odds(values, "Draw")
                away_odds = get_outcome_odds(values, "Away")
                fixture_odds_summary = f"<b>{away_team} @ {home_team}</b> | <i>{fixture_start_time}</i>\n \
                    {home_team.upper()}: {home_odds}\n \
                    DRAW: {draw_odds}\n \
                    {away_team.upper()}: {away_odds}\n\n"
                fixtures_odds_response += fixture_odds_summary
        return emojize(fixtures_odds_response, language="en")
    except Exception as e:
        LOGGER.error(f"Unexpected error when parsing today's footy odds: {e}")
    return None
