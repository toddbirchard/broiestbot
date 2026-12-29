"""Tests for applying matches in play to a league table (`!epltable`)."""

import asyncio
from copy import deepcopy
from typing import Dict, List, Optional
from unittest.mock import AsyncMock, patch

from broiestbot.commands.footy.standings import (
    LiveMatch,
    apply_live_matches,
    format_table_row,
    league_table_standings,
    live_matches_by_team,
)
from config import EPL_LEAGUE_ID, FOOTY_FIXTURES_ENDPOINT, FOOTY_STANDINGS_ENDPOINT
from tests.aiohttp_mocks import FakeResponse

ARSENAL, CITY, CHELSEA, SPURS = 42, 50, 49, 47


def standing(rank: int, team_id: int, name: str, points: int, wins: int, draws: int, losses: int, gf: int, ga: int):
    """Build one `/standings` row."""
    return {
        "rank": rank,
        "team": {"id": team_id, "name": name},
        "points": points,
        "goalsDiff": gf - ga,
        "all": {
            "played": wins + draws + losses,
            "win": wins,
            "draw": draws,
            "lose": losses,
            "goals": {"for": gf, "against": ga},
        },
    }


def table() -> List[dict]:
    """A four-team table, in official rank order."""
    return [
        standing(1, ARSENAL, "Arsenal", 40, 12, 4, 2, 35, 12),
        standing(2, CITY, "Manchester City", 39, 12, 3, 3, 38, 15),
        standing(3, CHELSEA, "Chelsea", 37, 11, 4, 3, 30, 16),
        standing(4, SPURS, "Tottenham", 30, 9, 3, 6, 28, 25),
    ]


def fixture(home: tuple, away: tuple, home_goals: Optional[int], away_goals: Optional[int], status="2H", elapsed=67):
    """Build one `/fixtures?live=all` entry; `home` / `away` are `(id, name)`."""
    return {
        "fixture": {"id": home[0] * 1000 + away[0], "status": {"short": status, "elapsed": elapsed}},
        "teams": {"home": {"id": home[0], "name": home[1]}, "away": {"id": away[0], "name": away[1]}},
        "goals": {"home": home_goals, "away": away_goals},
    }


class RoutingSession:
    """Fake aiohttp session serving responses by URL, since the two requests run concurrently."""

    def __init__(self, routes: Dict[str, FakeResponse]):
        self.routes = routes
        self.calls: List[tuple] = []

    def get(self, url: str, **kwargs) -> FakeResponse:
        self.calls.append((url, kwargs))
        return self.routes[url]


def run_table(routes: Dict[str, FakeResponse], live: bool = True) -> tuple:
    session = RoutingSession(routes)
    with patch("broiestbot.commands.footy.standings.get_http_session", AsyncMock(return_value=session)):
        result = asyncio.run(league_table_standings(EPL_LEAGUE_ID, live=live))
    return result, session


def standings_response() -> FakeResponse:
    return FakeResponse(json_data={"response": [{"league": {"standings": [table()]}}]})


# ---------------------------------------------------------------------------
# live_matches_by_team
# ---------------------------------------------------------------------------


def test_live_matches_are_seen_from_each_side():
    """Each team gets the match with its own goals first and the other side as opponent."""
    matches = live_matches_by_team([fixture((CHELSEA, "Chelsea"), (ARSENAL, "Arsenal"), 1, 2)])

    assert matches[ARSENAL] == LiveMatch("Chelsea", 2, 1, "2H", 67)
    assert matches[CHELSEA] == LiveMatch("Arsenal", 1, 2, "2H", 67)
    assert matches[ARSENAL].points == 3 and matches[CHELSEA].points == 0


def test_live_matches_treat_missing_goals_as_nil():
    """A just-kicked-off match can report null goals; it counts as 0-0."""
    matches = live_matches_by_team([fixture((CITY, "Manchester City"), (SPURS, "Tottenham"), None, None, "1H", 1)])

    assert matches[CITY].goals_for == 0 and matches[CITY].points == 1


def test_finished_matches_are_not_applied():
    """A match reported finished is already (or about to be) in the standings, so it's skipped."""
    assert live_matches_by_team([fixture((CITY, "Manchester City"), (SPURS, "Tottenham"), 3, 0, "FT", 90)]) == {}


def test_clock_shows_minute_or_status():
    assert LiveMatch("X", 0, 0, "2H", 67).clock == "67'"
    assert LiveMatch("X", 0, 0, "HT", 45).clock == "HT"


# ---------------------------------------------------------------------------
# apply_live_matches
# ---------------------------------------------------------------------------


def test_no_live_matches_leaves_table_unchanged():
    standings = table()
    rows = apply_live_matches(standings, {})

    assert [row.standing for row in rows] == standings
    assert all(row.live is None and row.movement == 0 for row in rows)


def test_live_result_updates_record_and_reranks():
    """City winning live overtakes Arsenal; both rows' records reflect the current score."""
    standings = table()
    original = deepcopy(standings)
    matches = live_matches_by_team([fixture((CITY, "Manchester City"), (ARSENAL, "Arsenal"), 2, 0)])

    rows = apply_live_matches(standings, matches)

    assert [row.standing["team"]["id"] for row in rows] == [CITY, ARSENAL, CHELSEA, SPURS]
    city, arsenal = rows[0], rows[1]
    assert city.standing["rank"] == 1 and city.movement == 1
    assert city.standing["points"] == 42 and city.standing["all"]["win"] == 13 and city.standing["all"]["played"] == 19
    assert city.standing["goalsDiff"] == 25 and city.standing["all"]["goals"]["for"] == 40
    assert arsenal.standing["rank"] == 2 and arsenal.movement == -1
    assert arsenal.standing["points"] == 40 and arsenal.standing["all"]["lose"] == 3
    assert rows[2].live is None and rows[2].movement == 0
    assert standings == original, "official standings must not be mutated"


def test_draw_adds_a_point_each():
    matches = live_matches_by_team([fixture((CHELSEA, "Chelsea"), (SPURS, "Tottenham"), 1, 1)])

    rows = {row.standing["team"]["id"]: row for row in apply_live_matches(table(), matches)}

    assert rows[CHELSEA].standing["points"] == 38 and rows[CHELSEA].standing["all"]["draw"] == 5
    assert rows[SPURS].standing["points"] == 31 and rows[SPURS].standing["all"]["draw"] == 4


def ranked_ids(city_gf: int, city_ga: int, city_goals: int, opponent_goals: int) -> List[int]:
    """Rank Arsenal (40pts, 30-10, idle) against City (37pts, playing live), returning team IDs in order."""
    standings = [
        standing(1, ARSENAL, "Arsenal", 40, 12, 4, 2, 30, 10),
        standing(2, CITY, "Manchester City", 37, 11, 4, 3, city_gf, city_ga),
    ]
    matches = live_matches_by_team(
        [fixture((CITY, "Manchester City"), (SPURS, "Tottenham"), city_goals, opponent_goals)]
    )
    return [row.standing["team"]["id"] for row in apply_live_matches(standings, matches)]


def test_level_on_points_ranks_on_goal_difference():
    """City win to draw level on 40pts; a +21 goal difference beats Arsenal's +20."""
    assert ranked_ids(28, 12, 5, 0) == [CITY, ARSENAL]


def test_level_on_goal_difference_ranks_on_goals_scored():
    """Level on points and goal difference (+20 each), the side which has scored more ranks higher."""
    assert ranked_ids(28, 9, 1, 0) == [ARSENAL, CITY]  # City 29 scored, Arsenal 30
    assert ranked_ids(29, 10, 2, 1) == [CITY, ARSENAL]  # City 31 scored, Arsenal 30


def test_full_tie_keeps_official_order():
    """Past points, GD and goals scored, the official table's order (head-to-head etc.) stands."""
    level = [
        standing(1, CHELSEA, "Chelsea", 40, 12, 4, 2, 30, 10),
        standing(2, ARSENAL, "Arsenal", 40, 12, 4, 2, 30, 10),
    ]
    assert [row.standing["team"]["id"] for row in apply_live_matches(level, {})] == [CHELSEA, ARSENAL]


# ---------------------------------------------------------------------------
# format_table_row
# ---------------------------------------------------------------------------


def test_live_row_is_marked_with_score_clock_and_movement():
    matches = live_matches_by_team([fixture((CITY, "Manchester City"), (ARSENAL, "Arsenal"), 2, 0)])
    rows = apply_live_matches(table(), matches)

    city = format_table_row(rows[0])
    arsenal = format_table_row(rows[1])
    chelsea = format_table_row(rows[2])

    assert (
        city
        == "<b>    1. :red_circle: Manchester City</b>: 42pts <i>(13W 3D 3L)</i> <b>2-0 v Arsenal</b> <i>67'</i> :up_arrow:1\n"
    )
    assert arsenal.endswith("<b>0-2 v Man City</b> <i>67'</i> :down_arrow:1\n")
    assert ":red_circle:" not in chelsea and "_arrow:" not in chelsea


def test_live_row_without_movement_has_no_arrow():
    matches = live_matches_by_team([fixture((CHELSEA, "Chelsea"), (SPURS, "Tottenham"), 0, 0, "HT", 45)])
    rows = apply_live_matches(table(), matches)

    assert format_table_row(rows[2]).endswith("<b>0-0 v Tottenham</b> <i>HT</i>\n")


# ---------------------------------------------------------------------------
# league_table_standings
# ---------------------------------------------------------------------------


def test_live_table_applies_matches_in_play():
    live = FakeResponse(json_data={"response": [fixture((CITY, "Manchester City"), (ARSENAL, "Arsenal"), 2, 0)]})
    result, session = run_table({FOOTY_STANDINGS_ENDPOINT: standings_response(), FOOTY_FIXTURES_ENDPOINT: live})

    assert "🔴 <i>Live table: 1 match in play</i>" in result
    assert result.index("Manchester City") < result.index("Arsenal")
    fixtures_call = next(kwargs for url, kwargs in session.calls if url == FOOTY_FIXTURES_ENDPOINT)
    assert fixtures_call["params"] == {"league": EPL_LEAGUE_ID, "live": "all"}


def test_live_table_with_nothing_in_play_is_the_official_table():
    live = FakeResponse(json_data={"response": []})
    live_result, _ = run_table({FOOTY_STANDINGS_ENDPOINT: standings_response(), FOOTY_FIXTURES_ENDPOINT: live})
    official_result, session = run_table({FOOTY_STANDINGS_ENDPOINT: standings_response()}, live=False)

    assert live_result == official_result
    assert "Live table" not in live_result and "🔴" not in live_result
    assert [url for url, _ in session.calls] == [FOOTY_STANDINGS_ENDPOINT]


def test_failed_live_fetch_falls_back_to_official_table():
    live = FakeResponse(status=500, text="boom")
    live_result, _ = run_table({FOOTY_STANDINGS_ENDPOINT: standings_response(), FOOTY_FIXTURES_ENDPOINT: live})
    official_result, _ = run_table({FOOTY_STANDINGS_ENDPOINT: standings_response()}, live=False)

    notice = "⚠️ <i>Live scores unavailable, showing the official table</i>\n"
    assert notice in live_result
    assert live_result.replace(notice, "") == official_result


def test_official_tiebreaks_survive_when_no_match_applies():
    rows = table()
    rows[1]["points"] = rows[0]["points"]
    rows[1]["goalsDiff"] = 99
    assert [row.standing for row in apply_live_matches(rows, {})] == rows
