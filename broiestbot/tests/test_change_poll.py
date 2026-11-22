"""Tests for how the bot schedules a change-or-stay poll's close and posts its results."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from broiestbot.bot import Bot
from config import CHATANGO_BOT_USERNAME

ROOM = "__pytest_room__"


@pytest.fixture
def bot() -> Bot:
    return Bot(username=CHATANGO_BOT_USERNAME, password="hunter2", rooms=[])


@pytest.fixture
def room(bot: Bot) -> MagicMock:
    """A joined room, registered on the bot the way `chatango.Client` registers one."""
    room = MagicMock()
    room.name = ROOM
    room.send_message = AsyncMock()
    bot.rooms[ROOM] = room
    return room


def vote(bot: Bot, started: bool) -> tuple:
    """
    Cast a vote through `create_message` with the poll module stubbed out.

    :returns: The reply, and the mock standing in for `Bot.add_task`.
    """
    with (
        patch("broiestbot.bot.change_or_stay_vote", return_value=("voted", started)),
        patch.object(bot, "add_task") as add_task,
        patch.object(Bot, "_close_change_poll", new=MagicMock(return_value="close-coroutine")),
    ):
        reply = asyncio.run(bot.create_message("changeorstayvote", "change", room_name=ROOM, user_name="alice"))
    return reply, add_task


def test_the_opening_vote_schedules_the_close(bot):
    reply, add_task = vote(bot, started=True)
    assert reply == "voted"
    add_task.assert_called_once_with("close-coroutine")


def test_later_votes_schedule_nothing(bot):
    """Only one timer per poll, or the results would be posted once per voter."""
    reply, add_task = vote(bot, started=False)
    assert reply == "voted"
    add_task.assert_not_called()


def close(bot: Bot, results) -> None:
    """Run the closer immediately, with `close_change_poll` returning `results` (or raising it)."""
    stub = MagicMock(side_effect=results) if isinstance(results, Exception) else MagicMock(return_value=results)
    with patch("broiestbot.bot.close_change_poll", new=stub):
        asyncio.run(bot._close_change_poll(ROOM, delay=0))


def test_results_are_posted_to_the_poll_s_room(bot, room):
    close(bot, "RESULTS")
    room.send_message.assert_awaited_once_with("RESULTS", use_html=True)


def test_room_is_matched_case_insensitively(bot, room):
    """`create_message` sees the lowercased room name; the registry keeps whatever was joined."""
    room.name = ROOM.upper()
    close(bot, "RESULTS")
    room.send_message.assert_awaited_once()


def test_empty_poll_posts_nothing(bot, room):
    close(bot, None)
    room.send_message.assert_not_awaited()


def test_a_room_the_bot_left_is_skipped(bot):
    close(bot, "RESULTS")  # no room registered; must not raise


def test_failures_never_escape_the_task(bot, room):
    """`complete_tasks` gathers every task, so an escaping exception would hit the run loop."""
    close(bot, RuntimeError("redis down"))
    room.send_message.assert_not_awaited()
    room.send_message.side_effect = RuntimeError("socket closed")
    close(bot, "RESULTS")
