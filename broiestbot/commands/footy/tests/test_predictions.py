"""Tests for the room prediction game (`broiestbot/commands/footy/predictions.py`)."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from broiestbot.commands.footy import predictions
from broiestbot.commands.footy.predictions import (
    fetch_fixtures_by_id,
    final_score,
    find_fixture,
    format_kickoff,
    normalize_team_name,
    parse_prediction,
    predict_fixture,
    score_prediction,
    settle,
    team_matches,
)
from config import (
    PREDICTION_EXACT_POINTS,
    PREDICTION_RESULT_POINTS,
    PREDICTION_SETTLE_BATCH_SIZE,
)
from tests.aiohttp_mocks import FakeResponse, patch_http_session

MODULE = "broiestbot.commands.footy.predictions"


def _fixture(fixture_id, home, away, kickoff, status="NS", home_id=None, away_id=None, fulltime=None, goals=None):
    return {
        "fixture": {
            "id": fixture_id,
            "timestamp": int(kickoff.replace(tzinfo=timezone.utc).timestamp()),
            "status": {"short": status},
        },
        "league": {"id": 39},
        "teams": {
            "home": {"id": home_id or hash(home) % 10000, "name": home},
            "away": {"id": away_id or hash(away) % 10000, "name": away},
        },
        "goals": goals or {"home": None, "away": None},
        "score": {"fulltime": fulltime or {"home": None, "away": None}},
    }


FUTURE = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) + timedelta(days=2)
PAST = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(hours=1)


@pytest.fixture(autouse=True)
def _clear_fixture_cache():
    predictions._UPCOMING_CACHE.clear()
    yield
    predictions._UPCOMING_CACHE.clear()


# --- parsing & matching -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("pool 2-1 palace", ("pool", 2, "palace", 1)),
        ("man city 3 : 0 fleetwood", ("man city", 3, "fleetwood", 0)),
        ("  Real   Madrid 10-0  Barca ", ("Real Madrid", 10, "Barca", 0)),
    ],
)
def test_parse_prediction(text, expected):
    assert parse_prediction(text) == expected


@pytest.mark.parametrize("text", ["", "pool to win", "pool 2-1", "2-1 palace", "pool 100-1 palace"])
def test_parse_prediction_rejects_garbage(text):
    assert parse_prediction(text) is None


def test_normalize_folds_accents_punctuation_and_filler():
    assert normalize_team_name("Atlético Madrid") == "atletico madrid"
    assert normalize_team_name("AFC Bournemouth") == "bournemouth"
    assert normalize_team_name("Brighton & Hove Albion") == "brighton hove albion"


@pytest.mark.parametrize(
    "query, team",
    [
        ("pool", "Liverpool"),
        ("palace", "Crystal Palace"),
        ("Crystal Palace", "Crystal Palace"),
        ("citeh", "Manchester City"),
        ("man city", "Manchester City"),
        ("spurs", "Tottenham"),
        ("atletico", "Atlético Madrid"),
        ("forest", "Nottingham Forest"),
        ("bournemouth", "AFC Bournemouth"),
    ],
)
def test_team_matches(query, team):
    assert team_matches(query, team)


@pytest.mark.parametrize(
    "query, team",
    [("pool", "Blackpool"), ("city", "Hull City"), ("ar", "Arsenal"), ("palace", "Liverpool")],
)
def test_team_does_not_match(query, team):
    assert not team_matches(query, team)


def test_find_fixture_keeps_score_beside_its_team_when_named_away_first():
    fixtures = [_fixture(1, "Crystal Palace", "Liverpool", FUTURE)]
    [match] = find_fixture(fixtures, "pool", 2, "palace", 1)
    assert (match.home_goals, match.away_goals) == (1, 2)


def test_find_fixture_home_first():
    fixtures = [_fixture(1, "Liverpool", "Crystal Palace", FUTURE)]
    [match] = find_fixture(fixtures, "pool", 2, "palace", 1)
    assert (match.home_goals, match.away_goals) == (2, 1)


def test_find_fixture_two_legs_resolve_to_the_soonest():
    later = _fixture(2, "Arsenal", "Chelsea", FUTURE + timedelta(days=3), home_id=1, away_id=2)
    sooner = _fixture(1, "Chelsea", "Arsenal", FUTURE, home_id=2, away_id=1)
    [match] = find_fixture([later, sooner], "arse", 1, "chelsea", 0)
    assert match.fixture["fixture"]["id"] == 1


def test_find_fixture_ambiguous_returns_all():
    fixtures = [
        _fixture(1, "Manchester City", "Fleetwood Town", FUTURE),
        _fixture(2, "Manchester United", "Fleetwood Town", FUTURE),
    ]
    assert len(find_fixture(fixtures, "manchester", 1, "fleetwood", 0)) == 2


# --- !predict flow ----------------------------------------------------------------------------


def _run_predict(args, fixtures, save=AsyncMock(return_value=False)):
    with (
        patch.object(predictions, "fetch_predictable_fixtures", AsyncMock(return_value=fixtures)),
        patch.object(predictions, "_save_prediction", save),
        patch.object(predictions, "get_preferred_timezone", AsyncMock(return_value="Europe/London")),
    ):
        return asyncio.run(predict_fixture("room-a", "todd", args))


def test_predict_saves_oriented_score():
    save = AsyncMock(return_value=False)
    reply = _run_predict("pool 2-1 palace", [_fixture(1, "Crystal Palace", "Liverpool", FUTURE)], save)
    _, _, match, kickoff = save.call_args.args
    assert (match.home_goals, match.away_goals) == (1, 2)
    assert kickoff == FUTURE
    assert "locked in" in reply and "Crystal Palace 1-2 Liverpool" in reply


def test_predict_again_reports_update():
    reply = _run_predict(
        "pool 2-1 palace", [_fixture(1, "Liverpool", "Crystal Palace", FUTURE)], AsyncMock(return_value=True)
    )
    assert "updated" in reply


def test_predict_after_kickoff_is_refused():
    save = AsyncMock()
    reply = _run_predict("pool 2-1 palace", [_fixture(1, "Liverpool", "Crystal Palace", PAST, status="1H")], save)
    save.assert_not_called()
    assert "too late" in reply


def test_predict_unknown_fixture():
    reply = _run_predict("pool 2-1 palace", [_fixture(1, "Arsenal", "Chelsea", FUTURE)])
    assert "couldn't find" in reply


def test_predict_bad_usage_shows_help():
    assert "usage" in _run_predict("pool to win", [])


def test_predict_escapes_user_text():
    reply = _run_predict("<b>x</b> 2-1 palace", [])
    assert "<b>x</b>" not in reply


def test_fixture_list_is_cached_and_partial_failures_skipped():
    calls = []

    async def fake_league(league_id):
        calls.append(league_id)
        return None if len(calls) == 1 else [{"id": league_id}]

    with patch.object(predictions, "_fetch_league_fixtures", fake_league):
        first = asyncio.run(predictions.fetch_predictable_fixtures())
        second = asyncio.run(predictions.fetch_predictable_fixtures())
    assert len(second) == len(first) + 1
    assert calls[-1] == calls[0]
    assert len(calls) == len(second) + 1


def test_fixture_list_none_when_every_league_fails():
    with patch.object(predictions, "_fetch_league_fixtures", AsyncMock(return_value=None)):
        assert asyncio.run(predictions.fetch_predictable_fixtures()) is None
    assert not predictions._UPCOMING_CACHE


# --- settlement -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "predicted, final, points",
    [
        ((2, 1), (2, 1), PREDICTION_EXACT_POINTS),
        ((2, 1), (3, 0), PREDICTION_RESULT_POINTS),
        ((1, 1), (0, 0), PREDICTION_RESULT_POINTS),
        ((0, 2), (1, 3), PREDICTION_RESULT_POINTS),
        ((2, 1), (1, 1), 0),
        ((2, 1), (0, 1), 0),
    ],
)
def test_score_prediction(predicted, final, points):
    assert score_prediction(predicted, final) == points


def test_final_score_uses_90_minutes_not_extra_time():
    fixture = _fixture(1, "A", "B", PAST, "AET", fulltime={"home": 1, "away": 1}, goals={"home": 2, "away": 1})
    assert final_score(fixture) == (1, 1)


def test_final_score_falls_back_to_goals():
    fixture = _fixture(1, "A", "B", PAST, "FT", goals={"home": 2, "away": 0})
    assert final_score(fixture) == (2, 0)


def _prediction(pid, fixture_id, home, away):
    return SimpleNamespace(id=pid, fixture_id=fixture_id, home_goals=home, away_goals=away)


def test_settle_scores_finished_voids_cancelled_and_skips_the_rest():
    pending = [
        _prediction(1, 100, 2, 1),
        _prediction(2, 100, 0, 0),
        _prediction(3, 200, 1, 0),
        _prediction(4, 300, 1, 0),
        _prediction(5, 400, 1, 0),
    ]
    fixtures = {
        100: _fixture(100, "A", "B", PAST, "FT", fulltime={"home": 2, "away": 1}),
        200: _fixture(200, "C", "D", PAST, "PST"),
        300: _fixture(300, "E", "F", PAST, "2H"),
        # 400 failed to fetch
    }
    settlements = {s.prediction_id: s for s in settle(pending, fixtures)}
    assert settlements[1].points == PREDICTION_EXACT_POINTS and settlements[1].final == (2, 1)
    assert settlements[2].points == 0 and not settlements[2].void
    assert settlements[3].void and settlements[3].points == 0
    assert 4 not in settlements and 5 not in settlements


def test_fetch_fixtures_by_id_batches_requests():
    ids = list(range(1, PREDICTION_SETTLE_BATCH_SIZE * 2 + 2))
    first = FakeResponse(json_data={"response": [_fixture(1, "A", "B", PAST, "FT")]})
    second = FakeResponse(json_data={"response": [_fixture(21, "C", "D", PAST, "FT")]})
    third = FakeResponse(status=500)
    with patch_http_session(MODULE, first, second, third) as mock:
        fixtures = asyncio.run(fetch_fixtures_by_id(ids))
    calls = mock.return_value.calls
    assert len(calls) == 3
    assert calls[0][2]["params"]["ids"] == "-".join(str(i) for i in range(1, PREDICTION_SETTLE_BATCH_SIZE + 1))
    assert set(fixtures) == {1, 21}


def test_settle_predictions_without_pending_costs_no_request():
    with (
        patch.object(predictions, "_fetch_unsettled_predictions", AsyncMock(return_value=[])),
        patch.object(predictions, "fetch_fixtures_by_id", AsyncMock()) as fetch,
    ):
        assert asyncio.run(predictions.settle_predictions()) == 0
    fetch.assert_not_called()


def test_settle_predictions_saves_outcomes():
    pending = [_prediction(1, 100, 2, 1)]
    fixtures = {100: _fixture(100, "A", "B", PAST, "FT", fulltime={"home": 2, "away": 1})}
    with (
        patch.object(predictions, "_fetch_unsettled_predictions", AsyncMock(return_value=pending)),
        patch.object(predictions, "fetch_fixtures_by_id", AsyncMock(return_value=fixtures)),
        patch.object(predictions, "_save_settlements", AsyncMock()) as save,
    ):
        assert asyncio.run(predictions.settle_predictions()) == 1
    [settlement] = save.call_args.args[0]
    assert settlement.points == PREDICTION_EXACT_POINTS


# --- formatting -------------------------------------------------------------------------------


def test_format_kickoff_in_user_timezone():
    kickoff = datetime(2026, 12, 20, 15, 0)
    assert format_kickoff(kickoff, "Europe/London") == "Sun Dec 20, 3:00pm"
    assert format_kickoff(kickoff, "America/New_York") == "Sun Dec 20, 10:00am"


def test_leaderboard_formats_standings():
    standings = [("obijas", 14, 3, 9, 20), ("<b>x</b>", 2, 0, 2, 5)]
    with (
        patch.object(predictions, "settle_predictions", AsyncMock(return_value=0)),
        patch.object(predictions, "_fetch_standings", AsyncMock(return_value=standings)),
    ):
        reply = asyncio.run(predictions.prediction_leaderboard("room-a", "todd"))
    assert "1. obijas: <b>14 pts</b> (3 exact, 9/20)" in reply
    assert "<b>x</b>" not in reply


def test_leaderboard_all_time_has_no_cutoff():
    with (
        patch.object(predictions, "settle_predictions", AsyncMock(return_value=0)),
        patch.object(predictions, "_fetch_standings", AsyncMock(return_value=[])) as fetch,
    ):
        reply = asyncio.run(predictions.prediction_leaderboard("room-a", "todd", "all"))
    assert fetch.call_args.args == ("room-a", None)
    assert "all time" in reply


def test_my_predictions_lists_pending_and_settled():
    pending = [
        SimpleNamespace(home_team="Liverpool", away_team="Crystal Palace", home_goals=2, away_goals=1, kickoff=FUTURE)
    ]
    settled = [
        SimpleNamespace(
            home_team="Arsenal",
            away_team="Tottenham",
            home_goals=1,
            away_goals=0,
            void=False,
            final_home_goals=2,
            final_away_goals=0,
            points=PREDICTION_RESULT_POINTS,
        ),
        SimpleNamespace(home_team="A", away_team="B", home_goals=1, away_goals=0, void=True, points=0),
    ]
    with (
        patch.object(predictions, "settle_predictions", AsyncMock(return_value=0)),
        patch.object(predictions, "_fetch_user_predictions", AsyncMock(return_value=(pending, settled))),
        patch.object(predictions, "get_preferred_timezone", AsyncMock(return_value="UTC")),
    ):
        reply = asyncio.run(predictions.my_predictions("room-a", "todd"))
    assert "Liverpool 2-1 Crystal Palace" in reply
    assert f"Arsenal 1-0 Tottenham → 2-0 (+{PREDICTION_RESULT_POINTS})" in reply
    assert "A 1-0 B → void" in reply


def test_rate_limit_is_retried_and_never_cached_as_empty():
    refused = FakeResponse(json_data={"response": [], "errors": {"rateLimit": "slow down"}})
    empty = FakeResponse(json_data={"response": []})
    with (
        patch.object(predictions, "FOOTY_LEAGUES", {"EPL": 39}),
        patch_http_session("broiestbot.commands.footy.upcoming", refused, refused, empty) as mock,
    ):
        assert asyncio.run(predictions.fetch_predictable_fixtures()) is None
        assert asyncio.run(predictions.fetch_predictable_fixtures()) == []
        assert asyncio.run(predictions.fetch_predictable_fixtures()) == []
        assert len(mock.return_value.calls) == 3


def test_concurrent_prediction_lookups_share_work():
    async def run():
        await asyncio.gather(*(predictions.fetch_predictable_fixtures() for _ in range(5)))
        await asyncio.gather(*(predictions.settle_predictions() for _ in range(5)))

    with (
        patch.object(predictions, "FOOTY_LEAGUES", {"EPL": 39}),
        patch.object(predictions, "_fetch_league_fixtures", AsyncMock(return_value=[])) as fetch,
        patch.object(predictions, "_fetch_unsettled_predictions", AsyncMock(return_value=[])) as settle,
    ):
        asyncio.run(run())
        fetch.assert_awaited_once()
        settle.assert_awaited_once()


def test_batch_updates_only_unsettled_rows():
    from sqlalchemy import create_engine, select

    from database.models import Prediction

    table = Prediction.__table__
    with create_engine("sqlite://").begin() as conn, patch.object(predictions, "async_session") as session:
        table.create(conn)
        conn.execute(
            table.insert(),
            [
                dict(
                    id=i,
                    room="r",
                    username="u",
                    fixture_id=i,
                    league_id=1,
                    home_team="h",
                    away_team="a",
                    home_goals=0,
                    away_goals=0,
                    kickoff=PAST,
                    points=None if i != 3 else 7,
                )
                for i in (1, 2, 3)
            ],
        )

        async def execute(statement, rows):
            conn.execute(statement, rows)

        db = session.begin.return_value.__aenter__.return_value
        db.execute = AsyncMock(side_effect=execute)
        asyncio.run(predictions._save_settlements([predictions.Settlement(i, 1, False, (2, 0)) for i in (1, 2, 3)]))
        db.execute.assert_awaited_once()
        assert list(conn.scalars(select(table.c.points).order_by(table.c.id))) == [1, 1, 7]
