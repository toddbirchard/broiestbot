"""Tests for the usage hints sent when a command is missing its argument."""

import asyncio
import inspect
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from broiestbot.bot import Bot
from broiestbot.commands.usage import COMMAND_ARGUMENTS, command_usage
from broiestbot.data.triggers import CachedCommand

ROOM = "__pytest_room__"


def send_command(chat_message: str, cmd_type: str) -> str:
    """Run a chat command whose DB row has the given type, returning the bot's only reply."""
    room = MagicMock()
    room.name = ROOM
    room.send_message = AsyncMock()
    row = CachedCommand(command="x", type=cmd_type, response="content")
    with patch("broiestbot.bot._db_fetch_command", AsyncMock(return_value=row)):
        asyncio.run(Bot(username="bot")._respond_if_bot_command(chat_message, room, "alice"))
    room.send_message.assert_awaited_once()
    return room.send_message.await_args.args[0]


@pytest.mark.parametrize("cmd_type", sorted(COMMAND_ARGUMENTS))
@pytest.mark.parametrize("chat_message", ["!thing", "!THING", "!thing   "])
def test_bare_command_replies_with_usage(cmd_type: str, chat_message: str):
    """The hint names the command the user typed, not its type, and tags them."""
    reply = send_command(chat_message, cmd_type)
    assert "@alice" in reply
    assert f"!thing &lt;{COMMAND_ARGUMENTS[cmd_type][0]}&gt;" in reply
    assert "ded" not in reply


def test_command_with_argument_reaches_its_handler():
    with patch("broiestbot.bot.get_stock", AsyncMock(return_value="$1")) as get_stock:
        assert send_command("!stock tsla", "stock") == "$1"
    get_stock.assert_awaited_once_with("tsla")


def test_command_without_required_argument_is_unaffected():
    assert send_command("!hello", "basic") == "content"
    assert command_usage("basic", "hello", "alice") is None


def test_every_type_requiring_an_argument_has_usage():
    """A new `cmd_type == "..." and args` branch without a hint would fall through to the error reply."""
    source = re.sub(r"^\s*#.*$", "", inspect.getsource(Bot.create_message), flags=re.M)
    conditions = re.findall(r'if cmd_type == "(\w+)"([^:]*):', source)
    required = {cmd_type for cmd_type, rest in conditions if re.search(r"\band args\b(?! is None)", rest)}
    assert required == set(COMMAND_ARGUMENTS)


def test_command_name_is_escaped():
    assert "!&lt;b&gt; " in command_usage("wiki", "<b>", "alice")
