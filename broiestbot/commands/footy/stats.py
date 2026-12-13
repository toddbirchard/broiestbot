"""Get general fixture stats for live fixtures."""

from typing import Optional, Tuple, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from broiestbot.data.timezones import get_preferred_timezone
from config import (
    FOOTY_FIXTURE_STATS_ENDPOINT,
    FOOTY_FIXTURES_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_LIVE_STATS_LEAGUES,
)

from .live import fetch_live_fixtures


async def footy_stats_for_live_fixtures(room: str, username: str) -> Optional[str]:
    """
    Fetch live fixture odds for EPL, LIGA, BUND, FA, UCL, EUROPA, etc.

    :param str username: Name of user who triggered the command.

    :returns: str
    """
    try:
        live_fixture_stats_response = "\n\n\n"
        tz_name = await get_preferred_timezone(room, username)
        for league_name, league_id in FOOTY_LIVE_STATS_LEAGUES.items():
            live_league_fixtures = await fetch_live_fixtures(league_id, tz_name)
            if live_league_fixtures and bool(live_league_fixtures) and live_league_fixtures != []:
                live_fixture_stats_response += f"<b>{league_name}</b>\n"
                for fixture in live_league_fixtures:
                    if fixture.get("fixture"):
                        fixture_id = fixture["fixture"]["id"]
                        raw_live_fixture_stats = await fetch_stats_per_live_fixture(fixture_id)
                        live_fixture_score = await get_fixture_score(fixture_id)
                        if raw_live_fixture_stats and live_fixture_score:
                            live_fixture_stats = parse_live_fixture_stats(raw_live_fixture_stats, live_fixture_score)
                            if live_fixture_stats:
                                live_fixture_stats_response += live_fixture_stats
        if live_fixture_stats_response != "\n\n\n":
            live_fixture_stats_response = live_fixture_stats_response.rsplit("\n-------------------\n\n", 1)[0]
            return emojize(live_fixture_stats_response, language="en")
        return emojize(f":warning: sry @{username} I couldn't find live fixtures bc im gay :warning:", language="en")
    except Exception as e:
        LOGGER.error(f"Unexpected error when serving live fixture stats: {e}")
    return None


async def fetch_stats_per_live_fixture(fixture_id: int) -> Optional[dict]:
    """
    Construct fixture stats for a single live fixture.

    :param int fixture_id: ID of a single live fixture.

    :returns: Optional[str]
    """
    try:
        params = {"fixture": fixture_id}
        session = await get_http_session()
        async with session.get(FOOTY_FIXTURE_STATS_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            fixture_stats = await resp.json(content_type=None)
            return cast(Optional[dict], fixture_stats["response"])
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching live fixtures: {e}")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching live fixtures: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching live fixtures: {e}")
    return None


def parse_live_fixture_stats(fixture_stats: dict, live_fixture_score: tuple[int, int]) -> Optional[str]:
    """
    Parse live fixture stats aggregated by team.

    return: str
    """
    try:
        fixture_stats_response = "\n"
        for i, team_fixture_stats in enumerate(fixture_stats):
            team_stats = unpack_team_statistics(team_fixture_stats["statistics"])
            team_name = team_fixture_stats["team"]["name"]
            possession = team_stats.get("Ball Possession", 0)
            sog = team_stats.get("Shots on Goal", 0)
            total_shots = team_stats.get("Total Shots", 0)
            fouls = team_stats.get("Fouls", 0)
            yellow_cards = team_stats.get("Yellow Cards", 0)
            red_cards = team_stats.get("Red Cards", 0)
            pass_accuracy = team_stats.get("Passes %", 0)
            xg = team_stats.get("expected_goals")
            if team_fixture_stats:
                fixture_stats_response += f"<b>{team_name} - {live_fixture_score[i]}</b>\n \
                                                :bar_chart: Possession: {possession}\n \
                                                :bullseye: Shots: {sog} SOG of {total_shots} total \n \
                                                :counterclockwise_arrows_button: Pass accuracy: {pass_accuracy}\n \
                                                :no_entry: Fouls: {fouls} (:yellow_square: {yellow_cards}, :red_square: {red_cards})\n \
                                                :soccer_ball: xG: {xg} \n"
            if i % 2 == 1 and i < len(team_fixture_stats):
                fixture_stats_response += "\n-------------------\n\n"
        return fixture_stats_response
    except ValueError as e:
        LOGGER.error(f"ValueError when parsing live fixture stats: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when parsing live fixture stats: {e}")
    return None


def unpack_team_statistics(team_stats_list: list) -> dict:
    """
    Normalize team stat data.

    :param list team_stats_list: List of team stats, where each stat is a "pair" of type and value.

    :returns: dict
    """
    team_stats = {}
    for stat in team_stats_list:
        team_stats[stat["type"]] = stat["value"] if stat["value"] else 0
    return team_stats


async def get_fixture_score(fixture_id: int) -> Optional[Tuple[int, int]]:
    """
    Fetch the current score for a given fixture.

    :param int fixture_id: ID of the fixture.

    :returns: Optional[Tuple[int, int]]
    """
    try:
        params = {"id": fixture_id}
        session = await get_http_session()
        async with session.get(FOOTY_FIXTURES_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            fixture_data = (await resp.json(content_type=None))["response"]
        if fixture_data and len(fixture_data) > 0:
            goals = fixture_data[0].get("goals", {})
            home_goals = goals.get("home", 0)
            away_goals = goals.get("away", 0)
            return home_goals, away_goals
        return 0, 0
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching fixture score: {e}")
    except KeyError as e:
        LOGGER.error(f"KeyError while fetching fixture score: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching fixture score: {e}")
    return None
