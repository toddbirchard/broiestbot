"""Parse schedule of today's upcoming NBA games."""

from datetime import datetime
from typing import Optional

from emoji import emojize
from logger import LOGGER

from .today import today_nba_games


async def upcoming_nba_games() -> Optional[str]:
    """
    Fetch all NBA games for the current date.

    :returns: str
    """
    games = await today_nba_games()
    return format_upcoming_games(games) if games is not None else "NBA schedule unavailable."


def format_upcoming_games(today_games: list[dict]) -> str:
    """Render the already fetched schedule once, including noon and morning tips."""
    try:
        lines = []
        for game in today_games:
            if game["status"]["short"] != "NS":
                continue
            away_team = game["teams"]["away"]["name"]
            home_team = game["teams"]["home"]["name"]
            start = datetime.strptime(game["time"], "%H:%M").strftime("%I:%M%p").lstrip("0").lower()
            lines.append(f"{away_team} @ {home_team} ({start})")
        if lines:
            return emojize("\n\n\n:basketball: <b>NBA Games Today:</b>\n", language="en") + "\n".join(lines)
    except LookupError as e:
        LOGGER.exception(f"LookupError while fetching NBA games: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching NBA games: {e}")
    return "No upcoming NBA games today."
