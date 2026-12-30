"""Get team standings for a given league."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from typing import Awaitable, Dict, List, Optional, TypeVar, cast

from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER

from config import (
    AALESUND_TEAM_ID,
    ELITESERIEN_LEAGUE_ID,
    FOOTY_FIXTURES_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_STANDINGS_ENDPOINT,
    FOOTY_XI_LIVE_STATUSES,
    MLS_LEAGUE_ID,
    OBOS_LIGAEN_ID,
)

from .util import (
    abbreviate_team_name,
    fetch_footy_response,
    get_season_year,
    wait_for_footy_request_slot,
)

T = TypeVar("T")


@dataclass(frozen=True)
class LiveMatch:
    """A match in play, seen from one side: that team's goals come first."""

    opponent: str
    goals_for: int
    goals_against: int
    status: str
    elapsed: Optional[int]

    @property
    def points(self) -> int:
        """Points the team would take if the match ended at the current score."""
        if self.goals_for > self.goals_against:
            return 3
        return 1 if self.goals_for == self.goals_against else 0

    @property
    def clock(self) -> str:
        """Match minute (`67'`), or the status itself when the clock isn't running (`HT`, `SUSP`)."""
        if self.status in ("1H", "2H", "ET", "LIVE") and self.elapsed is not None:
            return f"{self.elapsed}'"
        return self.status


@dataclass(frozen=True)
class TableRow:
    """A table position: the standing (live-adjusted, if `live` is set) and its move from the official rank."""

    standing: dict
    live: Optional[LiveMatch] = None
    movement: int = 0


async def league_table_standings(league_id: int, live: bool = False) -> Optional[str]:
    """
    Get table standings for a given league.

    API-Football's standings only refresh about hourly, so they never include matches in play. With
    `live`, the league's in-play fixtures are fetched alongside them and applied at their current
    score, re-ranking the table as if every live match ended now. A failed live fetch falls back to
    the official table, and says so.

    :param int league_id: ID of league to get table standings for.
    :param bool live: Whether to apply matches in play to the table.

    :returns: Optional[str]
    """
    try:
        live_fixtures: Optional[List[dict]] = None
        if live:
            league_table_response, live_fixtures = await asyncio.gather(
                _paced(fetch_league_table_standings(league_id)),
                _paced(fetch_live_league_fixtures(league_id)),
            )
        else:
            league_table_response = await fetch_league_table_standings(league_id)
        if league_table_response:
            standings = league_table_response[0]["league"]["standings"][0]
            live_matches = live_matches_by_team(live_fixtures or [])
            standings_table = "\n\n\n\n"
            if live and live_fixtures is None:
                standings_table += ":warning: <i>Live scores unavailable, showing the official table</i>\n"
            if live_matches:
                # Each match in play indexes both of its teams.
                matches_in_play = len(live_matches) // 2
                plural = "match" if matches_in_play == 1 else "matches"
                standings_table += f":red_circle: <i>Live table: {matches_in_play} {plural} in play</i>\n"
            for row in apply_live_matches(standings, live_matches):
                standings_table += format_table_row(row)
            if standings:
                return emojize(standings_table, language="en")
        return emojize(":warning: Couldn't fetch standings :warning:", language="en")
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching {league_id} standings: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching {league_id} standings: {e}")
    return None


async def _paced(coro: Awaitable[T]) -> T:
    """
    Await an API-Football request once the process-wide per-second budget has a slot for it.

    :param Awaitable[T] coro: Request to run.

    :returns: T
    """
    await wait_for_footy_request_slot()
    return await coro


async def fetch_live_league_fixtures(league_id: int) -> Optional[List[dict]]:
    """
    Fetch every match in play in a league, for applying to its table.

    Unlike `live.py:fetch_live_fixtures`, fixtures are *not* passed through `filter_league_fixtures`:
    a team-filtered league would otherwise drop the matches of every club it isn't following, and a
    table needs all of them.

    :param int league_id: ID of footy league.

    :returns: Optional[List[dict]]: None when the request failed, as distinct from nothing in play.
    """
    try:
        session = await get_http_session()
        return await fetch_footy_response(
            session,
            FOOTY_FIXTURES_ENDPOINT,
            {"league": league_id, "live": "all"},
            FOOTY_HTTP_HEADERS,
            f"live fixtures for league {league_id} table",
        )
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching live fixtures for league {league_id} table: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching live fixtures for league {league_id} table: {e}")
    return None


def live_matches_by_team(fixtures: List[dict]) -> Dict[int, LiveMatch]:
    """
    Index matches in play by team ID, each seen from that team's side.

    Fixtures whose status isn't in play (`FOOTY_XI_LIVE_STATUSES`) are skipped, so a match which
    finished between the request and the reply is never counted on top of the standings.

    :param List[dict] fixtures: Fixtures from `/fixtures?live=all`.

    :returns: Dict[int, LiveMatch]
    """
    matches: Dict[int, LiveMatch] = {}
    for fixture in fixtures:
        status = (fixture.get("fixture") or {}).get("status") or {}
        if status.get("short") not in FOOTY_XI_LIVE_STATUSES:
            continue
        teams = fixture.get("teams") or {}
        home, away = teams.get("home") or {}, teams.get("away") or {}
        if home.get("id") is None or away.get("id") is None:
            continue
        goals = fixture.get("goals") or {}
        home_goals, away_goals = goals.get("home") or 0, goals.get("away") or 0
        elapsed = status.get("elapsed")
        matches[home["id"]] = LiveMatch(away.get("name", ""), home_goals, away_goals, status["short"], elapsed)
        matches[away["id"]] = LiveMatch(home.get("name", ""), away_goals, home_goals, status["short"], elapsed)
    return matches


def apply_live_matches(standings: List[dict], live_matches: Dict[int, LiveMatch]) -> List[TableRow]:
    """
    Apply matches in play to a table at their current score, and re-rank it.

    Teams are ranked on points, then goal difference, then goals scored (the Premier League's
    tie-breakers short of head-to-head). Any tie past those keeps the official table's order, so with
    nothing in play the table comes back unchanged. The standings passed in are never mutated.

    :param List[dict] standings: One league table's rows from `/standings`, in official rank order.
    :param Dict[int, LiveMatch] live_matches: Matches in play, from `live_matches_by_team`.

    :returns: List[TableRow]: in live rank order, each with its rank rewritten.
    """
    if not any(row["team"]["id"] in live_matches for row in standings):
        return [TableRow(row) for row in standings]
    adjusted = []
    for standing in standings:
        match = live_matches.get(standing["team"]["id"])
        if match is None:
            adjusted.append((standing, None))
            continue
        standing = deepcopy(standing)
        record = standing["all"]
        record["played"] = record.get("played", 0) + 1
        record["win" if match.points == 3 else "draw" if match.points == 1 else "lose"] += 1
        goals = record.setdefault("goals", {})
        goals["for"] = (goals.get("for") or 0) + match.goals_for
        goals["against"] = (goals.get("against") or 0) + match.goals_against
        standing["points"] += match.points
        standing["goalsDiff"] = standing.get("goalsDiff", 0) + match.goals_for - match.goals_against
        adjusted.append((standing, match))

    ranked = sorted(
        enumerate(adjusted),
        key=lambda item: (
            -item[1][0]["points"],
            -item[1][0].get("goalsDiff", 0),
            -((item[1][0]["all"].get("goals") or {}).get("for") or 0),
            item[0],
        ),
    )
    rows = []
    for new_rank, (_, (standing, match)) in enumerate(ranked, start=1):
        official_rank = standing["rank"]
        if new_rank != official_rank:
            standing = {**standing, "rank": new_rank}
        rows.append(TableRow(standing, match, official_rank - new_rank))
    return rows


def format_table_row(row: TableRow) -> str:
    """
    Render one table position; a team in play gets a live marker, its score & clock, and its move.

    :param TableRow row: Table position to render.

    :returns: str, un-emojized, ending in a newline.
    """
    standing = row.standing
    rank, team, points = standing["rank"], standing["team"]["name"], standing["points"]
    record = standing["all"]
    marker = ":red_circle: " if row.live else ""
    text = (
        f"<b>{rank:5}. {marker}{team}</b>: {points}pts "
        f"<i>({record['win']}W {record['draw']}D {record['lose']}L)</i>"
    )
    if row.live:
        match = row.live
        score = f"{match.goals_for}-{match.goals_against} v {abbreviate_team_name(match.opponent)}"
        text += f" <b>{score}</b> <i>{match.clock}</i>"
        if row.movement > 0:
            text += f" :up_arrow:{row.movement}"
        elif row.movement < 0:
            text += f" :down_arrow:{-row.movement}"
    return f"{text}\n"


async def fetch_league_table_standings(league_id: int) -> Optional[dict]:
    """
    Fetch league table standings for a given league.

    :param int league_id: ID of league to get table standings for.

    :returns: Optional[dict]
    """
    try:
        params = {"league": league_id, "season": get_season_year(league_id)}
        session = await get_http_session()
        async with session.get(FOOTY_STANDINGS_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            if resp.status == 200:
                standings = await resp.json(content_type=None)
                return cast(Optional[dict], standings.get("response"))
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching {league_id} standings: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching {league_id} standings: {e}")
    return None


async def aafk_league_table_standings() -> Optional[str]:
    """
    Get table standings for whichever Norwegian league Aalesund currently play in.

    Aalesund yo-yo between Eliteserien and OBOS-Ligaen, so the league is resolved per
    request rather than hardcoded.

    :returns: Optional[str]
    """
    try:
        league_id = await fetch_team_current_league(AALESUND_TEAM_ID, (ELITESERIEN_LEAGUE_ID, OBOS_LIGAEN_ID))
        if league_id is None:
            return emojize(":warning: Couldn't determine which league AAFK are in :warning:", language="en")
        league_table_response = await fetch_league_table_standings(league_id)
        if league_table_response:
            league_name = league_table_response[0]["league"]["name"]
            standings_table = f"\n\n\n\n<b>:Norway: {league_name.upper()}</b>\n"
            standings = league_table_response[0]["league"]["standings"][0]
            for standing in standings:
                rank = standing["rank"]
                team = abbreviate_team_name(standing["team"]["name"])
                points = standing["points"]
                wins = standing["all"]["win"]
                draws = standing["all"]["draw"]
                losses = standing["all"]["lose"]
                goal_diff = standing["goalsDiff"]
                row = f"<b>{rank}. {team}</b> {points}pts <i>({wins}W {draws}D {losses}L, {goal_diff}GD)</i>"
                if standing["team"]["id"] == AALESUND_TEAM_ID:
                    row += " :fire:"
                standings_table += f"{row}\n"
            return emojize(standings_table, language="en")
        return emojize(":warning: Couldn't fetch standings :warning:", language="en")
    except KeyError as e:
        LOGGER.exception(f"KeyError while fetching AAFK standings: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when fetching AAFK standings: {e}")
    return None


async def fetch_team_current_league(team_id: int, eligible_league_ids: tuple) -> Optional[int]:
    """
    Determine which of a team's possible leagues they currently have a table position in.

    :param int team_id: ID of footy team to resolve the current league of.
    :param tuple eligible_league_ids: League IDs the team could plausibly be in, in order of preference.

    :returns: Optional[int]
    """
    try:
        params = {"team": team_id, "season": get_season_year(eligible_league_ids[0])}
        session = await get_http_session()
        async with session.get(FOOTY_STANDINGS_ENDPOINT, headers=FOOTY_HTTP_HEADERS, params=params) as resp:
            if resp.status == 200:
                standings = await resp.json(content_type=None)
                league_ids = [league["league"]["id"] for league in standings.get("response", [])]
                for league_id in eligible_league_ids:
                    if league_id in league_ids:
                        return cast(Optional[int], league_id)
                LOGGER.warning(f"Team {team_id} not found in leagues {eligible_league_ids}; found {league_ids}")
    except ClientError as e:
        LOGGER.error(f"ClientError while resolving current league for team {team_id}: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when resolving current league for team {team_id}: {e}")
    return None


async def mls_standings() -> Optional[str]:
    """
    Fetch and parse standings for MLS (regular season).

    :returns: Optional[str]
    """
    try:
        mls_standings_response = await fetch_league_table_standings(MLS_LEAGUE_ID)
        if mls_standings_response:
            standings_table = "\n\n\n\n"
            for i, conference in enumerate(mls_standings_response[0]["league"]["standings"]):
                conference_table = mls_conference_standings(conference)
                if conference_table:
                    standings_table += conference_table
                if i == 0:
                    standings_table += "\n\n"
                elif standings_table != "\n\n\n\n":
                    return emojize(standings_table, language="en")
        return emojize(":warning: Couldn't fetch standings :warning:", language="en")
    except ClientError as e:
        LOGGER.error(f"ClientError while fetching {MLS_LEAGUE_ID} standings: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when fetching {MLS_LEAGUE_ID} standings: {e}")
    return None


def mls_conference_standings(conference_standings: dict):
    """
    Parse standings for a given MLS conference.

    :param dict conference_standings: MLS standings for East OR West conference.

    :returns: str
    """
    try:
        conference_standings_table = ""
        conference_standings_table += f"<b>{conference_standings[0]['group'].upper()}</b>\n"
        for team_standing in conference_standings:
            rank = team_standing["rank"]
            name = abbreviate_team_name(team_standing["team"]["name"])
            points = team_standing["points"]
            wins = team_standing["all"]["win"]
            draws = team_standing["all"]["draw"]
            losses = team_standing["all"]["lose"]
            goalDiff = team_standing["goalsDiff"]
            form = (
                team_standing["form"]
                .replace("W", ":green_circle:")
                .replace("L", ":red_circle:")
                .replace("D", ":white_circle:")
            )
            conference_standings_table += (
                f"<b>{rank}. {name}</b> {points}pts <i>({wins}W {draws}D {losses}L, {goalDiff}GD)</i> {form}\n"
            )
        if conference_standings_table != "":
            return f"{conference_standings_table}\n"
    except KeyError as e:
        LOGGER.error(f"KeyError when parsing MLS conference standings: {e}")
    except Exception as e:
        LOGGER.error(f"Unexpected error when parsing MLS conference standings: {e}")
