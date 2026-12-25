"""Chatango refusing the bot must leave a trace in the logs."""

import asyncio
from unittest.mock import patch

import pytest
from chatango import Room

from broiestbot.bot import CHATANGO_REFUSAL_EVENTS, Bot


def _receive(command: str):
    """Feed a raw Chatango command to a real `Room` the bot listens to, returning the patched logger."""

    async def run():
        room = Room("testroom")
        room.add_listener(Bot(username="broiestbot"))
        await room._receive_command(command)
        listener = next(iter(room.listeners))
        await asyncio.gather(*[task for task in listener.tasks if not task.done()])
        listener.end_tasks()

    with patch("broiestbot.bot.LOGGER") as logger:
        asyncio.run(run())
    return logger


@pytest.mark.parametrize("command", ["proxybanned", "ratelimited:5", "show_nlp", "verificationrequired", "tb:60"])
def test_refusals_are_logged(command):
    logger = _receive(command)
    logger.warning.assert_called_once()
    assert "testroom" in logger.warning.call_args.args[0]


def test_refusal_details_are_logged():
    message = _receive("ratelimited:5").warning.call_args.args[0]
    assert "ratelimited" in message and "5" in message


def test_other_events_are_not_logged():
    _receive("groupflagsupdate:0").warning.assert_not_called()


def test_every_refusal_is_an_event_the_library_raises():
    """A misspelled event name would silently never match."""
    names = {
        const for name in dir(Room) if name.startswith("_rcmd_") for const in getattr(Room, name).__code__.co_consts
    }
    assert set(CHATANGO_REFUSAL_EVENTS) <= names
