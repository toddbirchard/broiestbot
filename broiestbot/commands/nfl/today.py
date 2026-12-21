"""NFL games scheduled for today with scores & odds."""

from datetime import datetime
from typing import List, Optional, cast

import pytz
from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from config import NFL_GAMES_URL, NFL_HTTP_HEADERS, TIMEZONE_US_EASTERN


async def get_today_nfl_games() -> Optional[str]:
    """
    Get summary of all live NFL games, scores and odds.

    :returns: str
    """
    try:
        games = await fetch_today_nfl_games()
        if games:
            game_summaries = "\n\n\n\n"
            for game in games:
                try:
                    game_summaries += format_nfl_game(game)
                except (LookupError, TypeError, ValueError):
                    LOGGER.warning("Skipping malformed NFL game")
            if not game_summaries.strip():
                return "NFL schedule unavailable."
            return game_summaries
        return emojize(
            ":prohibited: :american_football: bruh there's no NFL today MORAN!! :american_football: :prohibited:",
            language="en",
        )
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching live NFL games: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching live NFL games: {e}")
    return None


async def fetch_today_nfl_games() -> Optional[List[dict]]:
    """
    Get summary of NFL games scheduled today; includes scores and odds.

    :returns: Optional[List[dict]]
    """
    try:
        todays_date = datetime.now(pytz.timezone("America/New_York")).strftime("%Y-%m-%d")
        params = {"league": "NFL", "date": todays_date}
        session = await get_http_session()
        async with session.get(NFL_GAMES_URL, headers=NFL_HTTP_HEADERS, params=params) as resp:
            games = await resp.json(content_type=None)
            return cast(Optional[List[dict]], games.get("results"))
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching NFL games: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching NFL games: {e}")
    return None


def format_nfl_game(game: dict) -> str:
    """
    Construct a summary of an NFL fixture.

    :params dict game: Dictionary summary of a single live NFL fixture.

    :returns: str
    """
    # fmt: off
    fixture_status = game["status"]
    away_team_score = ""
    home_team_score = ""
    fixture_start_time = datetime.fromisoformat(game["schedule"]["date"]).astimezone(TIMEZONE_US_EASTERN)
    fixture_display_start_time = fixture_start_time.strftime("%b %d, %I:%M%p").replace(", 0", ", ")
    away_team_city = game["teams"]["away"]["abbreviation"]
    away_team_name = game["teams"]["away"]["mascot"]
    home_team_city = game["teams"]["home"]["abbreviation"]
    home_team_name = game["teams"]["home"]["mascot"]
    if fixture_status == "in progress":
        fixture_current_period = game["scoreboard"]["currentPeriod"]
        fixture_period_time_remaining = game["scoreboard"]["periodTimeRemaining"]
    if fixture_status != "scheduled":
        away_team_score = f"({game['scoreboard']['score']['away']})"
        home_team_score = f"({game['scoreboard']['score']['home']})"
    summary = f"<b>{away_team_city} {away_team_name} {away_team_score} @ {home_team_city} {home_team_name} {home_team_score}</b>\n"
    if fixture_status == "final":
        summary += ":chequered_flag: <i>FINAL</i>\n"
    if fixture_status == "scheduled":
        summary += f":calendar: {fixture_display_start_time}\n"
    if fixture_status == "in progress":
        summary += f":one-thirty: Period {fixture_current_period}, {fixture_period_time_remaining}\n"
    odds = game.get("odds") or []
    if odds and isinstance(odds[0], dict):
        spread = (odds[0].get("spread") or {}).get("current") or {}
        moneyline = (odds[0].get("moneyline") or {}).get("current") or {}
        for side, city in (("away", away_team_city), ("home", home_team_city)):
            line, price = spread.get(side), moneyline.get(side + "Odds")
            if isinstance(line, (float,int)) and isinstance(price,(float,int)):
                summary += f"<b>{city}</b> {line:+} ({price:+})\n"
    summary += "\n"
    # fmt: on
    return emojize(summary, language="en")
