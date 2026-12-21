"""Commands related to Sleeper Fantasy Football."""

from collections import defaultdict
from html import escape
from typing import Any

from aiohttp import ClientError
from http_client import get_http_session, request_timeout
from logger import LOGGER

from config import SLEEPER_LEAGUE_ID

SLEEPER_API = "https://api.sleeper.app/v1"


async def _fetch_sleeper_json(endpoint: str) -> Any:
    """Fetch a JSON payload using the shared session."""
    session = await get_http_session()
    async with session.get(f"{SLEEPER_API}/{endpoint}", timeout=request_timeout(10)) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


def _format_score(matchup: dict, roster_names: dict[int, str]) -> str:
    """Format one roster's name and score, honoring a commissioner's override."""
    roster_id = matchup["roster_id"]
    name = escape(roster_names.get(roster_id, f"Roster {roster_id}"))
    points = matchup.get("custom_points")
    if points is None:
        points = matchup.get("points")
    score = f"{points:.2f}" if points is not None else "score unavailable"
    return f"{name} <b>{score}</b>"


async def fetch_sleeper_matchups(username: str) -> str:
    """
    Return the configured Sleeper league's current-week scoreboard.

    :param str username: Chatango user who requested the scoreboard.
    :returns: Chatango HTML with weekly scores or an explanation if unavailable.
    """
    if not SLEEPER_LEAGUE_ID:
        return "No Sleeper league is configured."

    try:
        state = await _fetch_sleeper_json("state/nfl")
        week = state["week"]
        if week is None or week == 0:
            return f"Sorry @{escape(username)}, Sleeper has no current NFL week."
        if not isinstance(week, int) or isinstance(week, bool) or week < 0:
            raise ValueError("Unexpected Sleeper NFL week")

        league = f"league/{SLEEPER_LEAGUE_ID}"
        matchups = await _fetch_sleeper_json(f"{league}/matchups/{week}")
        if not isinstance(matchups, list):
            raise ValueError("Unexpected Sleeper matchup response")
        if not matchups:
            return f"No Sleeper matchups are available for Week {week}."

        users = await _fetch_sleeper_json(f"{league}/users")
        rosters = await _fetch_sleeper_json(f"{league}/rosters")
        owners = {user["user_id"]: user for user in users}
        roster_names = {}
        for roster in rosters:
            roster_id = roster["roster_id"]
            owner = owners.get(roster.get("owner_id"), {})
            metadata = owner.get("metadata") or {}
            roster_names[roster_id] = metadata.get("team_name") or owner.get("display_name") or f"Roster {roster_id}"

        groups: dict[int, list[dict]] = defaultdict(list)
        unpaired = []
        for matchup in matchups:
            matchup_id = matchup.get("matchup_id")
            if matchup_id is None:
                unpaired.append(matchup)
            else:
                groups[matchup_id].append(matchup)

        lines = [f"\n\n🏈 <b>Sleeper Week {week} scoreboard</b> 🏈\n"]
        for matchup_id in sorted(groups):
            teams = sorted(groups[matchup_id], key=lambda team: team["roster_id"])
            if len(teams) == 2 and teams[0]["roster_id"] != teams[1]["roster_id"]:
                lines.append(" vs ".join(_format_score(team, roster_names) for team in teams))
            else:
                unpaired.extend(teams)
        for team in sorted(unpaired, key=lambda team: team["roster_id"]):
            lines.append(f"{_format_score(team, roster_names)} (no opponent listed)")
        return "\n".join(lines)
    except (ClientError, TimeoutError, KeyError, TypeError, ValueError) as error:
        LOGGER.warning("Could not load Sleeper scoreboard: {}", type(error).__name__)
        return "Sleeper scores are unavailable right now."
