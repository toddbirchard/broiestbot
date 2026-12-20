"""Match breakdown of all live fixtures."""

import asyncio
from typing import List, Optional, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from config import (
    FOOTY_FIXTURES_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_LIVE_FIXTURE_EVENTS_ENDPOINT,
    FOOTY_LIVE_SCORED_LEAGUES,
)

from .util import (
    fetch_footy_response,
    filter_league_fixtures,
    footy_request_limiter,
    gather_limited,
)


async def footy_live_fixtures(username: str, subs=False) -> str:
    """
    Fetch live fixtures for EPL, LIGA, BUND, FA, UCL, EUROPA, etc.

    :param str username: Name of user who triggered the command.
    :param bool subs: Whether to include substitutions in match summaries.

    :returns: str
    """
    live_fixtures = "\n\n\n"
    limiter = footy_request_limiter()
    # Leagues are built concurrently, sharing one cap on in-flight requests, then the first six
    # with live fixtures are kept in config order — the same six the sequential loop picked.
    leagues = await asyncio.gather(
        *(
            footy_live_fixtures_per_league(league_id, league_name, username, subs=subs, limiter=limiter)
            for league_name, league_id in FOOTY_LIVE_SCORED_LEAGUES.items()
        )
    )
    for live_league_fixtures in [league for league in leagues if league is not None][:6]:
        live_fixtures += live_league_fixtures + "\n"
    if live_fixtures == "\n\n\n":
        return emojize(":warning: No live fixtures :warning:", language="en")
    return live_fixtures


async def footy_live_fixtures_per_league(
    league_id: int, league_name: str, username: str, subs=False, limiter: Optional[asyncio.Semaphore] = None
) -> Optional[str]:
    """
    Construct summary of events for all live fixtures in a given league.

    :param int league_id: ID of footy league/cup.
    :param str league_name: Name of league or cup fixtures belong to.
    :param str username: Name of user who triggered the command.
    :param bool subs: Whether to include substitutions in match summaries.
    :param Optional[asyncio.Semaphore] limiter: Request cap shared with the other leagues of one
        command; a league fetched on its own gets one of its own.

    :returns: Optional[str]
    """
    try:
        live_fixtures = "\n\n\n\n"
        limiter = limiter or footy_request_limiter()
        async with limiter:
            fixtures = await fetch_live_fixtures(league_id)
        if fixtures:
            fixture_events = await gather_limited(
                limiter, (fetch_events_per_live_fixture(fixture["fixture"]["id"]) for fixture in fixtures)
            )
            live_fixtures += emojize(f"<b>{league_name}</b>\n", language="en")
            for i, (fixture, fixture_events_response) in enumerate(zip(fixtures, fixture_events)):
                home_team = fixture["teams"]["home"].get("name", "")
                away_team = fixture["teams"]["away"].get("name", "")
                home_score = fixture["goals"].get("home", "")
                away_score = fixture["goals"].get("away", "")
                elapsed = fixture["fixture"]["status"].get("elapsed", "")
                venue = fixture["fixture"]["venue"].get("name", "")
                live_fixture = f'<b>{away_team} {away_score} @ {home_team} {home_score}</b>\n<i>{venue}, {elapsed}"</i>'
                live_fixtures += live_fixture
                if fixture_events_response:
                    live_fixture_events = parse_events_per_live_fixture(fixture_events_response, subs=subs)
                    if live_fixture_events is not None:
                        live_fixtures += live_fixture_events
                if i < len(fixtures):
                    live_fixtures += "\n\n\n"
            if live_fixtures != "\n\n\n\n":
                return live_fixtures
        return None
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching live fixtures: {e}")
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching live fixtures: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching live fixtures: {e}")
    return None


async def fetch_live_fixtures(league_id: int) -> Optional[List[dict]]:
    """
    Fetch live footy fixtures across EPL, LIGA, BUND, FA, UCL, EUROPA, etc.

    No `timezone` is sent: it only reformats timestamps like `fixture.date`, and live replies show
    the score & elapsed minute, never a kickoff time. (Callers used to pass the username as the
    timezone, which API-Football tolerated.)

    :param int league_id: ID of footy league/cup.

    :returns: Optional[List[dict]]
    """
    try:
        params: dict[str, str | int] = {"league": league_id, "live": "all"}
        session = await get_http_session()
        fixtures = await fetch_footy_response(
            session, FOOTY_FIXTURES_ENDPOINT, params, FOOTY_HTTP_HEADERS, f"live fixtures for league {league_id}"
        )
        if fixtures is not None:
            return await filter_league_fixtures(fixtures, league_id)
    except ClientError as e:
        LOGGER.exception(f"ClientError while fetching footy fixtures: {e}")
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching footy fixtures: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching footy fixtures: {e}")
    return None


async def fetch_events_per_live_fixture(fixture_id: int) -> Optional[List[dict]]:
    """
    Construct timeline of events for a single live fixture.

    :param int fixture_id: ID of a single live fixture.

    :returns: Optional[dict]
    """
    try:
        params = {"fixture": fixture_id}
        session = await get_http_session()
        async with session.get(FOOTY_LIVE_FIXTURE_EVENTS_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            events = await resp.json(content_type=None)
            return cast(Optional[List[dict]], events.get("response"))
    except ClientError as e:
        LOGGER.exception(f"ClientError while compiling events in live fixture: {e}")
    except KeyError as e:
        LOGGER.exception(f"KeyError while compiling events in live fixture: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error while compiling events in live fixture: {e}")
    return None


def parse_events_per_live_fixture(events: List[dict], subs=False) -> Optional[str]:
    """
    Construct a human-readable timeline of events for a single live fixture.

    :param dict events: Notable events for a single live fixture.
    :param bool subs: Whether to include substitutions in match summaries.

    :returns: Optional[str]
    """
    try:
        event_log = "\n"
        for event in events:
            time_elapsed = (event.get("time") or {}).get("elapsed")
            player_name = (event.get("player") or {}).get("name")
            assisting_player = (event.get("assist") or {}).get("name") or ""
            event_comments = f" <i>({event['comments']})</i>" if event.get("comments") is not None else ""
            event_type = event.get("type") or ""
            event_detail = event.get("detail") or ""
            if time_elapsed:
                time_elapsed = f'{time_elapsed}"'
            if player_name and time_elapsed:
                if "Goal" in event_detail and event_type == "Var":
                    event_log += emojize(
                        f":cross_mark: :soccer_ball: {player_name} <i>({event_detail})</i>, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Yellow Card":
                    event_log += emojize(
                        f":yellow_square: {player_name}{event_comments}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Second Yellow card":
                    event_log += emojize(
                        f":yellow_square::red_square: {player_name}{event_comments}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Red Card":
                    event_log += emojize(
                        f":red_square: {player_name}{event_comments}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Normal Goal":
                    event_log += emojize(
                        f":soccer_ball: {event_type}, {player_name}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Penalty":
                    event_log += emojize(
                        f":goal_net: :soccer_ball: (PEN), {player_name}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_detail == "Own Goal":
                    via_str = f"(via {assisting_player})" if assisting_player else ""
                    event_log += emojize(
                        f":skull: :soccer_ball: {player_name} {via_str}, {time_elapsed}\n",
                        language="en",
                    )
                elif event_type == "subst" and assisting_player and subs is True:
                    event_log += emojize(
                        f":red_triangle_pointed_down: {player_name} :evergreen_tree: {assisting_player}, {time_elapsed}\n",
                        language="en",
                    )
        return event_log
    except LookupError as e:
        LOGGER.exception(f"LookupError while compiling events in live fixture: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error while compiling events in live fixture: {e}")
    return None
