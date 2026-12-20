"""Get general fixture stats for live fixtures."""

from typing import Optional, Tuple, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from config import (
    FOOTY_FIXTURE_STATS_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_LIVE_STATS_LEAGUES,
)

from .live import fetch_live_fixtures
from .util import footy_request_limiter, gather_limited


async def footy_stats_for_live_fixtures(room: str, username: str) -> Optional[str]:
    """
    Fetch live fixture odds for EPL, LIGA, BUND, FA, UCL, EUROPA, etc.

    :param str username: Name of user who triggered the command.

    :returns: str
    """
    try:
        live_fixture_stats_response = "\n\n\n"
        limiter = footy_request_limiter()
        # Every league's live fixtures in one concurrent wave, then every fixture's stats in a second.
        leagues = list(FOOTY_LIVE_STATS_LEAGUES.items())
        fixtures_by_league = await gather_limited(limiter, (fetch_live_fixtures(league_id) for _, league_id in leagues))
        live_fixtures = [
            fixture
            for league_fixtures in fixtures_by_league
            for fixture in league_fixtures or []
            if fixture.get("fixture")
        ]
        fixture_stats = await gather_limited(
            limiter, (fetch_stats_per_live_fixture(fixture["fixture"]["id"]) for fixture in live_fixtures)
        )
        stats_by_fixture = {id(fixture): stats for fixture, stats in zip(live_fixtures, fixture_stats)}
        for (league_name, _), league_fixtures in zip(leagues, fixtures_by_league):
            if league_fixtures:
                live_fixture_stats_response += f"<b>{league_name}</b>\n"
                for fixture in league_fixtures:
                    raw_live_fixture_stats = stats_by_fixture.get(id(fixture))
                    if raw_live_fixture_stats:
                        # The live fixtures payload already carries the score; it used to be re-fetched per fixture.
                        live_fixture_stats = parse_live_fixture_stats(raw_live_fixture_stats, fixture_score(fixture))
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


def fixture_score(fixture: dict) -> Tuple[int, int]:
    """
    Read the current score off a fixture from the live fixtures payload.

    :param dict fixture: Single fixture as returned by `fetch_live_fixtures`.

    :returns: Tuple[int, int] — home & away goals.
    """
    goals = fixture.get("goals") or {}
    return goals.get("home", 0), goals.get("away", 0)
