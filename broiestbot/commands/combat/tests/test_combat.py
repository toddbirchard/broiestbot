"""Tests for `!mma`, `!boxing` and `!fight` (`broiestbot/commands/combat/`)."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from broiestbot.commands.combat import boxing, mma
from tests.aiohttp_mocks import FakeResponse, patch_http_session

MMA_MODULE = "broiestbot.commands.combat.mma"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _fight(fight_id, slug, when, first, second, status="NS", is_main=False, winner=None, category="Lightweight"):
    return {
        "id": fight_id,
        "date": when.isoformat(),
        "timestamp": int(when.timestamp()),
        "slug": slug,
        "is_main": is_main,
        "category": category,
        "status": {"short": status},
        "fighters": {
            "first": {"id": fight_id * 10, "name": first, "winner": winner == first},
            "second": {"id": fight_id * 10 + 1, "name": second, "winner": winner == second},
        },
    }


@pytest.fixture(autouse=True)
def _clear_caches():
    mma._SEASON_CACHE.clear()
    boxing._CARD_CACHE.clear()
    yield
    mma._SEASON_CACHE.clear()
    boxing._CARD_CACHE.clear()


@pytest.fixture
def tz():
    with (
        patch.object(mma, "get_preferred_timezone", AsyncMock(return_value="America/New_York")),
        patch.object(boxing, "get_preferred_timezone", AsyncMock(return_value="America/New_York")),
    ):
        yield


# --- grouping & formatting --------------------------------------------------------------------


def test_events_group_by_card_and_put_main_event_first():
    day = NOW + timedelta(days=3)
    fights = [
        _fight(1, "UFC 400", day, "Prelim A", "Prelim B"),
        _fight(2, "UFC 400", day + timedelta(hours=3), "Main A", "Main B"),
        _fight(3, "UFC 400", day + timedelta(hours=2), "Co A", "Co B"),
        _fight(4, "UFC FN", day + timedelta(days=7), "X", "Y"),
    ]
    events = mma.group_events(fights)
    assert [len(event) for event in events] == [3, 1]
    assert [f["id"] for f in events[0]] == [2, 3, 1]


def test_is_main_flag_is_promoted():
    day = NOW + timedelta(days=3)
    fights = [
        _fight(1, "UFC 400", day, "Flagged A", "Flagged B", is_main=True),
        _fight(2, "UFC 400", day + timedelta(hours=3), "Late A", "Late B"),
    ]
    assert mma.group_events(fights)[0][0]["id"] == 1


def test_card_escapes_and_skips_cancelled_bouts():
    day = NOW + timedelta(days=3)
    event = [
        _fight(1, "UFC <400>", day, "A", "B"),
        _fight(2, "UFC <400>", day, "C", "D", status="CANC"),
    ]
    card = mma.format_card(event, "UTC")
    assert "UFC &lt;400&gt;" in card
    assert "A vs B" in card and "C vs D" not in card


def test_outcome_puts_winner_first_with_method():
    fight = _fight(1, "UFC", NOW, "Loser", "Winner", status="FT", winner="Winner")
    result = {"won_type": "KO/TKO", "round": 2, "minute": "3:21"}
    assert mma._format_outcome(fight, result) == "<b>Winner</b> def. Loser (KO/TKO, R2 3:21)"


def test_outcome_without_winner():
    fight = _fight(1, "UFC", NOW, "A", "B", status="FT")
    assert mma._format_outcome(fight) == "A vs B (no winner)"


# --- !mma -------------------------------------------------------------------------------------


def test_mma_card_shows_recent_results_then_next_card(tz):
    fights = [
        _fight(1, "UFC 399", NOW - timedelta(hours=20), "Old A", "Old B", status="FT", winner="Old A"),
        _fight(2, "UFC 400", NOW + timedelta(days=5), "New A", "New B"),
        _fight(3, "UFC 398", NOW - timedelta(days=10), "Stale A", "Stale B", status="FT", winner="Stale A"),
    ]
    with (
        patch.object(mma, "API_SPORTS_KEY", "key"),
        patch.object(mma, "fetch_nearby_fights", AsyncMock(return_value=fights)),
    ):
        reply = asyncio.run(mma.mma_card("room-a", "todd"))
    assert reply.index("UFC 399") < reply.index("UFC 400")
    assert "<b>Old A</b> def. Old B" in reply
    assert "Stale" not in reply


def test_mma_card_without_key_uses_llm(tz):
    with (
        patch.object(mma, "API_SPORTS_KEY", ""),
        patch.object(mma, "llm_fight_card", AsyncMock(return_value="llm card")) as llm,
        patch.object(mma, "fetch_nearby_fights", AsyncMock()) as fetch,
    ):
        assert asyncio.run(mma.mma_card("room-a", "todd")) == "llm card"
    fetch.assert_not_called()
    assert llm.call_args.args == ("MMA", "room-a", "todd", "America/New_York")


def test_mma_card_falls_back_to_llm_when_feed_fails(tz):
    with (
        patch.object(mma, "API_SPORTS_KEY", "key"),
        patch.object(mma, "fetch_nearby_fights", AsyncMock(return_value=None)),
        patch.object(mma, "llm_fight_card", AsyncMock(return_value="llm card")),
    ):
        assert asyncio.run(mma.mma_card("room-a", "todd")) == "llm card"


def test_season_fights_are_cached():
    body = {"errors": [], "response": [_fight(1, "UFC", NOW, "A", "B")]}
    with patch_http_session(MMA_MODULE, FakeResponse(json_data=body)) as mock:
        asyncio.run(mma.fetch_season_fights(2026))
        asyncio.run(mma.fetch_season_fights(2026))
    assert len(mock.return_value.calls) == 1


def test_api_errors_in_a_200_are_failures():
    """API-Sports reports a bad key or spent quota as a 200 with `errors` set."""
    body = {"errors": {"token": "Error/Missing application key."}, "response": []}
    with patch_http_session(MMA_MODULE, FakeResponse(json_data=body)):
        assert asyncio.run(mma.fetch_season_fights(2026)) is None
    assert 2026 not in mma._SEASON_CACHE


def test_http_errors_are_failures():
    with patch_http_session(MMA_MODULE, FakeResponse(status=500)):
        assert asyncio.run(mma.fetch_season_fights(2026)) is None


# --- !fight -----------------------------------------------------------------------------------


def test_fight_lookup_from_mma_feed(tz):
    last = _fight(7, "UFC 399", NOW - timedelta(days=30), "Jones", "Miocic", status="FT", winner="Jones")
    upcoming = _fight(8, "UFC 401", NOW + timedelta(days=40), "Jones", "Aspinall")
    responses = [
        FakeResponse(json_data={"response": [{"id": 70, "name": "Jon Jones"}]}),
        FakeResponse(json_data={"response": [upcoming, last]}),
        FakeResponse(json_data={"response": [{"won_type": "KO/TKO", "round": 3}]}),
    ]
    with (
        patch.object(mma, "API_SPORTS_KEY", "key"),
        patch_http_session(MMA_MODULE, *responses),
        patch.object(mma, "llm_fighter_lookup", AsyncMock()) as llm,
    ):
        reply = asyncio.run(mma.fighter_lookup("room-a", "todd", "jon jones"))
    llm.assert_not_called()
    assert "Jon Jones" in reply
    assert "last: <b>Jones</b> def. Miocic (KO/TKO, R3)" in reply
    assert "next: Jones vs Aspinall, UFC 401" in reply


def test_unknown_mma_fighter_falls_back_to_llm(tz):
    with (
        patch.object(mma, "API_SPORTS_KEY", "key"),
        patch_http_session(MMA_MODULE, FakeResponse(json_data={"response": []})),
        patch.object(mma, "llm_fighter_lookup", AsyncMock(return_value="wilder lost")) as llm,
    ):
        reply = asyncio.run(mma.fighter_lookup("room-a", "todd", "wilder"))
    assert reply == "wilder lost"
    assert llm.call_args.args[1] == "wilder"


def test_fight_without_key_goes_straight_to_llm(tz):
    with (
        patch.object(mma, "API_SPORTS_KEY", ""),
        patch.object(mma, "_get_json", AsyncMock()) as get,
        patch.object(mma, "llm_fighter_lookup", AsyncMock(return_value="answer")),
    ):
        assert asyncio.run(mma.fighter_lookup("room-a", "todd", "fury")) == "answer"
    get.assert_not_called()


def test_fight_needs_a_name(tz):
    assert "usage" in asyncio.run(mma.fighter_lookup("room-a", "todd", "  "))


# --- !boxing ----------------------------------------------------------------------------------


def test_boxing_card_prompt_and_cache(tz):
    with patch.object(boxing, "ask_llm", AsyncMock(return_value="\n\n\ncard")) as ask:
        first = asyncio.run(boxing.boxing_card("room-a", "todd"))
        second = asyncio.run(boxing.boxing_card("room-b", "someone"))
    assert first == second == "\n\n\ncard"
    ask.assert_awaited_once()
    prompt = ask.call_args.args[0]
    assert "boxing" in prompt and "America/New_York" in prompt


def test_boxing_error_reply_is_not_cached(tz):
    with patch.object(boxing, "ask_llm", AsyncMock(return_value="i am trash, sry m8")) as ask:
        asyncio.run(boxing.boxing_card("room-a", "todd"))
        asyncio.run(boxing.boxing_card("room-a", "todd"))
    assert ask.await_count == 2


def test_fighter_prompt_neutralises_quotes():
    with patch.object(boxing, "ask_llm", AsyncMock(return_value="x")) as ask:
        asyncio.run(boxing.llm_fighter_lookup("boxing", 'tyson "the" fury', "room-a", "todd", "UTC"))
    assert "\"tyson 'the' fury\"" in ask.call_args.args[0]


def test_card_crossing_midnight_utc_stays_one_event():
    start = datetime(2026, 12, 19, 22, 0, tzinfo=timezone.utc)
    fights = [
        _fight(1, "UFC 400", start, "Prelim A", "Prelim B"),
        _fight(2, "UFC 400", start + timedelta(hours=4), "Main A", "Main B"),
    ]
    assert len(mma.group_events(fights)) == 1


def test_reused_slug_weeks_apart_is_two_events():
    fights = [
        _fight(1, "UFC Fight Night", NOW + timedelta(days=1), "A", "B"),
        _fight(2, "UFC Fight Night", NOW + timedelta(days=8), "C", "D"),
    ]
    assert len(mma.group_events(fights)) == 2
