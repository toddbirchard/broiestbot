"""Tests for the Sleeper scoreboard and its Chatango command route."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientConnectionError

from broiestbot.bot import Bot
from broiestbot.commands.nfl import sleeper
from tests.aiohttp_mocks import FakeResponse, FakeSession


@pytest.fixture
def mock_sleeper(monkeypatch):
    """Set up a fake league and intercept all Sleeper HTTP requests."""
    monkeypatch.setattr(sleeper, "SLEEPER_LEAGUE_ID", "test-league")

    def install(*responses):
        session = FakeSession(responses)
        monkeypatch.setattr(sleeper, "get_http_session", AsyncMock(return_value=session))
        return session

    return install


def test_scoreboard_reaches_chat_with_correct_opponents_and_points(mock_sleeper):
    matchups = [
        {"matchup_id": 3, "roster_id": 60, "points": 55},
        {"matchup_id": 1, "roster_id": 20, "points": 25},
        {"matchup_id": None, "roster_id": 70, "points": 0},
        {"matchup_id": 2, "roster_id": 40, "points": 75, "custom_points": 0},
        {"matchup_id": 1, "roster_id": 10, "points": 89.5, "custom_points": None},
        {"matchup_id": 2, "roster_id": 30, "points": 40, "custom_points": 45},
        {"matchup_id": 3, "roster_id": 50, "points": 54.25},
        {"matchup_id": 4, "roster_id": 80},
        {"matchup_id": None, "roster_id": 90, "points": 1},
    ]
    users = [
        {"user_id": "u2", "display_name": "Second", "metadata": None},
        {"user_id": "u1", "display_name": "First", "metadata": {"team_name": "Birds & <Bro>"}},
    ]
    rosters = [
        {"roster_id": 20, "owner_id": "u2"},
        {"roster_id": 60, "owner_id": "unknown"},
        {"roster_id": 10, "owner_id": "u1"},
        {"roster_id": 40, "owner_id": None},
    ]
    session = mock_sleeper(
        FakeResponse(json_data={"week": 14}),
        FakeResponse(json_data=matchups),
        FakeResponse(json_data=users),
        FakeResponse(json_data=rosters),
    )
    room = MagicMock(name="chatroom")
    room.name = "test-room"
    room.send_message = AsyncMock()
    bot = Bot(username="bot", rooms=[])
    with patch(
        "broiestbot.bot._db_fetch_command", AsyncMock(return_value=SimpleNamespace(type="sleeper", response=None))
    ):
        asyncio.run(bot._process_command("!sleeper", room, "tester", SimpleNamespace(ip="")))
    room.send_message.assert_awaited_once_with(
        "\n".join(
            [
                "\n\n🏈 <b>Sleeper Week 14 scoreboard</b> 🏈\n",
                "Birds &amp; &lt;Bro&gt; <b>89.50</b> vs Second <b>25.00</b>",
                "Roster 30 <b>45.00</b> vs Roster 40 <b>0.00</b>",
                "Roster 50 <b>54.25</b> vs Roster 60 <b>55.00</b>",
                "Roster 70 <b>0.00</b> (no opponent listed)",
                "Roster 80 <b>score unavailable</b> (no opponent listed)",
                "Roster 90 <b>1.00</b> (no opponent listed)",
            ]
        ),
        use_html=True,
    )
    assert [call[1].removeprefix(sleeper.SLEEPER_API) for call in session.calls] == [
        "/state/nfl",
        "/league/test-league/matchups/14",
        "/league/test-league/users",
        "/league/test-league/rosters",
    ]


def test_unconfigured_league_does_not_call_sleeper(monkeypatch):
    monkeypatch.setattr(sleeper, "SLEEPER_LEAGUE_ID", None)
    get_session = AsyncMock()
    monkeypatch.setattr(sleeper, "get_http_session", get_session)
    assert asyncio.run(sleeper.fetch_sleeper_matchups("tester")) == "No Sleeper league is configured."
    get_session.assert_not_awaited()


def test_no_current_week(mock_sleeper):
    session = mock_sleeper(FakeResponse(json_data={"week": 0}))
    assert asyncio.run(sleeper.fetch_sleeper_matchups("tester")) == "Sorry @tester, Sleeper has no current NFL week."
    assert len(session.calls) == 1


def test_no_matchups_for_week(mock_sleeper):
    session = mock_sleeper(FakeResponse(json_data={"week": 14}), FakeResponse(json_data=[]))
    assert asyncio.run(sleeper.fetch_sleeper_matchups("tester")) == "No Sleeper matchups are available for Week 14."
    assert len(session.calls) == 2


@pytest.mark.parametrize(
    "failure", [FakeResponse(status=503), FakeResponse(json_data={"error": "bad shape"}), ClientConnectionError()]
)
def test_sleeper_errors_are_not_reported_as_empty_or_offseason(mock_sleeper, failure):
    mock_sleeper(FakeResponse(json_data={"week": 14}), failure)
    assert asyncio.run(sleeper.fetch_sleeper_matchups("tester")) == "Sleeper scores are unavailable right now."
