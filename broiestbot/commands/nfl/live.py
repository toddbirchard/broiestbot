"""Live NFL game stats."""

import asyncio
from datetime import datetime
from typing import List, Optional, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session, request_timeout
from logger import LOGGER

from config import NFL_LIVE_GAMES_URL, NFL_LIVE_HTTP_HEADERS, STREAM_REQUEST_CONCURRENCY


async def get_live_nfl_game_summaries(username: str) -> str:
    """
    Get passing and rushing leaders for live NFL game.

    :param str username: Username of user requesting live NFL game summaries.

    :returns: str
    """
    try:
        game_summaries = "\n\n\n"
        games = await fetch_live_nfl_games()
        if games:
            gate = asyncio.Semaphore(STREAM_REQUEST_CONCURRENCY)

            async def events(game):
                async with gate:
                    return await fetch_live_nfl_game_events(game["game"]["id"])

            results = await asyncio.gather(*(events(game) for game in games))
            for game, game_events in zip(games, results):
                game_summaries += parse_live_nfl_game_summary(game)
                if game_events:
                    game_summaries += parse_live_nfl_scoring_events(game_events) or ""
            return game_summaries
        return emojize(f":tired_face: aw jeez @{username} idt theres any tovalaball on rn :tired_face:", language="en")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching live NFL games: {e}")
        return emojize(":no_entry: NFL scores unavailable :no_entry:", language="en")


async def fetch_live_nfl_games() -> Optional[List[dict]]:
    """
    Fetch live NFL games.

    :returns: Optional[List[dict]]
    """
    try:
        now = datetime.now()
        current_year = now.year - (now.month <= 2)
        params: dict[str, str | int] = {"league": 1, "season": current_year, "live": "all"}
        session = await get_http_session()
        async with session.get(
            NFL_LIVE_GAMES_URL, headers=NFL_LIVE_HTTP_HEADERS, params=params, timeout=request_timeout(30)
        ) as resp:
            games = await resp.json(content_type=None)
            return cast(Optional[List[dict]], games.get("response"))
    except ClientError as e:
        LOGGER.error(f"ClientError when fetching live NFL games: {e}")
        raise e
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching live NFL games: {e}")
    return None


def parse_live_nfl_game_summary(game: dict) -> str:
    """
    Parse live NFL game.

    :params dict game: Dictionary summary of a single live NFL fixture.

    :returns: str
    """
    try:
        venue = game["game"]["venue"]["name"]
        quarter = game["game"]["status"]["short"]
        game_clock = game["game"]["status"]["timer"]
        home_team_name = game["teams"]["home"]["name"]
        home_team_score = game["scores"]["home"]["total"]
        away_team_name = game["teams"]["away"]["name"]
        away_team_score = game["scores"]["away"]["total"]
        return emojize(
            f"<b>{away_team_name} ({away_team_score}) @ {home_team_name} ({home_team_score})</b>\n \
            :stadium: {venue}\n \
            :eight-thirty: <i>({quarter} {game_clock})</i>\n",
            language="en",
        )
    except Exception as e:
        raise RuntimeError(f"{__name__}: {e}") from e


async def fetch_live_nfl_game_events(game_id: int):
    """
    Get scoring events for a given live NFL game.

    :param int game_id: ID of live NFL game.

    :returns: dict
    """
    try:
        params = {"id": game_id}
        session = await get_http_session()
        async with session.get(
            f"{NFL_LIVE_GAMES_URL}/events", headers=NFL_LIVE_HTTP_HEADERS, params=params, timeout=request_timeout(30)
        ) as resp:
            events = await resp.json(content_type=None)
            return events.get("response")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching live NFL games: {e}")


def parse_live_nfl_scoring_events(game_events: dict) -> Optional[str]:
    """
    Parse live NFL scoring events.

    :params dict game_events: Dictionary of scoring events for a given live NFL game.

    :returns: str
    """
    try:
        game_event_summary = ""
        for event in game_events:
            game_event_type = f"<b>* {event['type']}</b>:"
            game_event_description = f"{event['comment']}\n"
            game_event_summary += f"{game_event_type} {game_event_description}"
        return emojize(game_event_summary, language="en")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when parsing live NFL scoring events: {e}")
    return None
