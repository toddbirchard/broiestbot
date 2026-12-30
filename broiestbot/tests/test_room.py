"""Tests for rejoining rooms after a lost or refused connection."""

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest

from broiestbot import room as room_module
from broiestbot.bot import Bot
from broiestbot.room import ReconnectingRoom


class Connection:
    """Websocket which completes Chatango's handshake, then drops when told to."""

    def __init__(self, reply="ok:owner:1:N:anon:0:127.0.0.1::0"):
        self.closed = False
        self.incoming = asyncio.Queue()
        self.reply = reply

    async def send_str(self, data):
        if data.startswith("v"):
            self.push("v:15:15")
        elif data.startswith("bauth"):
            self.push(self.reply)

    def push(self, command):
        self.incoming.put_nowait(aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, command, None))

    def drop(self):
        self.incoming.put_nowait(aiohttp.WSMessage(aiohttp.WSMsgType.CLOSED, None, None))

    async def receive(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True


@pytest.fixture
def delays(monkeypatch):
    """Skip the waits between attempts, recording how long each would have been."""
    waited = []
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        waited.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(room_module, "asyncio", SimpleNamespace(sleep=sleep, current_task=asyncio.current_task))
    return waited


async def wait_until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture(autouse=True)
def no_outside_requests():
    with (
        patch.object(ReconnectingRoom, "load_profile", AsyncMock()),
        patch.object(ReconnectingRoom, "_request_initial_data", AsyncMock()),
    ):
        yield


def refused_connect(room, failures):
    """Fail as `Room.connect` does when Chatango's server refuses the connection."""

    async def connect(*_):
        failures.append(1)
        await room.disconnect()
        raise TimeoutError

    return connect


def test_rejoins_after_reconnect_attempts_are_refused(delays):
    """The outage of December 30: a drop, then refused connections, must still end back in the room."""

    async def check():
        bot = Bot("", "", ["test"])
        connections = []
        refusals = [aiohttp.ClientConnectionError("refused")] * 3

        async def ws_connect(*_, **__):
            if connections and refusals:
                raise refusals.pop()
            connections.append(Connection())
            return connections[-1]

        # `_send_command` on a refused connection sends nothing, so shorten the wait for its reply.
        real_send = ReconnectingRoom.send_command

        async def send_command(self, *args, timeout=10.0, **kwargs):
            return await real_send(self, *args, timeout=0.05, **kwargs)

        with (
            patch("chatango.connection.get_aiohttp_session") as session,
            patch.object(ReconnectingRoom, "send_command", send_command),
        ):
            session.return_value.ws_connect = ws_connect
            task = asyncio.create_task(bot.run(forever=True))
            await wait_until(lambda: "test" in bot.rooms and bot.rooms["test"].connected)
            await asyncio.sleep(0.1)
            connections[0].drop()
            await wait_until(lambda: len(connections) == 2 and bot.rooms["test"].connected)
            assert not refusals
            assert delays == [3, 6, 12, 24]
            await bot.rooms["test"].disconnect()
            bot.end_tasks()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(check())


def test_delay_is_capped(delays):
    async def check():
        room = ReconnectingRoom("test")
        failures = []
        room.connect = refused_connect(room, failures)
        task = asyncio.create_task(room.listen(reconnect=True))
        await wait_until(lambda: len(failures) > 7)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        assert delays[:7] == [3, 6, 12, 24, 48, 60, 60]

    asyncio.run(check())


def test_stops_when_access_is_denied(delays):
    async def check():
        room = ReconnectingRoom("test")
        with patch("chatango.connection.get_aiohttp_session") as session:
            session.return_value.ws_connect = AsyncMock(side_effect=lambda *_, **__: Connection(reply="denied"))
            real_send = room.send_command
            room.send_command = lambda *args, timeout=10.0, **kwargs: real_send(*args, timeout=0.05, **kwargs)
            async with asyncio.timeout(2):
                await room.listen(reconnect=True)
        assert session.return_value.ws_connect.await_count == 1
        assert delays == []

    asyncio.run(check())


def test_cancelling_a_joined_room_ends_it(delays):
    async def check():
        room = ReconnectingRoom("test")
        with patch("chatango.connection.get_aiohttp_session") as session:
            session.return_value.ws_connect = AsyncMock(side_effect=lambda *_, **__: Connection())
            task = asyncio.create_task(room.listen(reconnect=True))
            await wait_until(lambda: room.connected)
            await asyncio.sleep(0.1)
            task.cancel()
            done, _ = await asyncio.wait([task], timeout=2)
            await room.disconnect()
        assert done
        assert delays == []

    asyncio.run(check())


def test_deliberate_disconnect_ends_the_room(delays):
    async def check():
        room = ReconnectingRoom("test")
        with patch("chatango.connection.get_aiohttp_session") as session:
            session.return_value.ws_connect = AsyncMock(side_effect=lambda *_, **__: Connection())
            task = asyncio.create_task(room.listen(reconnect=True))
            await wait_until(lambda: room.connected)
            await asyncio.sleep(0.1)
            await room.disconnect()
            await asyncio.wait_for(task, 2)
        assert delays == []

    asyncio.run(check())
