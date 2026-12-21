"""Parse live NBA scores, or fallback to upcoming games."""

from typing import Optional

from aiohttp import ClientError
from emoji import emojize
from logger import LOGGER

from .today import today_nba_games
from .upcoming import format_upcoming_games


async def live_nba_games() -> Optional[str]:
    """
    Fetch all live NBA games.

    :returns: str
    """
    try:
        games = "\n\n\n"
        today_games = await today_nba_games()
        if today_games is None:
            return "NBA schedule unavailable."
        if not today_games:
            return "No NBA games today."
        live_games = [
            game for game in today_games if game["status"]["short"] != "NS" and game["status"]["short"] != "FT"
        ]
        if len(live_games) > 0:
            games += emojize(":basketball: <b>Live NBA Games:</b>\n", language="en")
            for game in live_games:
                away_team = game["teams"]["away"]["name"]
                away_team_score = game["scores"]["away"]["total"]
                home_team = game["teams"]["home"]["name"]
                home_team_score = game["scores"]["home"]["total"]
                game_clock = game["status"]["timer"]
                games += f"{away_team} <b>{away_team_score}</b> @ {home_team} <b>{home_team_score}</b>\n{game_clock}\n"
            return games
        return "No live NBA games.\n" + format_upcoming_games(today_games)
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching NBA games: {e}")
    except LookupError as e:
        LOGGER.exception(f"LookupError while fetching NBA games: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching NBA games: {e}")
    return None
