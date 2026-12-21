"""Bot readiness, restart and shutdown."""

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asgi

from broiestbot.bot import Bot


async def status(live=False):
    send = AsyncMock()
    await asgi._handle_http(send, live)
    return send.await_args_list[0].args[0]["status"]


def test_health_checks_task_and_room(monkeypatch):
    async def check():
        bot = Bot()
        monkeypatch.setattr(asgi, "_bot", bot)
        monkeypatch.setattr(asgi, "_bot_task", asyncio.current_task())
        assert await status(True) == 200
        assert await status() == 503
        room = SimpleNamespace(name="test", connected=True)
        bot.rooms["test"] = room
        bot.ready_rooms.add("test")
        assert await status() == 200
        room.connected = False
        assert await status() == 503
        await bot.on_disconnect(room)
        assert not bot.ready_rooms
        completed = asyncio.create_task(asyncio.sleep(0))
        await completed
        monkeypatch.setattr(asgi, "_bot_task", completed)
        assert await status(True) == await status() == 503

    asyncio.run(check())


def test_restart_after_failure_and_clean_cancel(monkeypatch):
    async def check():
        restarted = asyncio.Event()

        async def run(bot, forever):
            if not attempts:
                attempts.append(bot)
                raise RuntimeError("failed")
            restarted.set()
            await asyncio.Event().wait()

        attempts = []
        monkeypatch.setattr(asgi, "BOT_RESTART_DELAY", 0)
        with patch.object(Bot, "run", run):
            task = asyncio.create_task(asgi._run_bot(["test"]))
            await asyncio.wait_for(restarted.wait(), 1)
            assert asgi._bot is not attempts[0]
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            assert asgi._bot is None

    asyncio.run(check())


def test_missing_room_fails_before_opening_database():
    send = AsyncMock()
    with (
        patch.object(asgi, "ENVIRONMENT", "test"),
        patch.object(asgi, "CHATANGO_TEST_ROOM", ""),
        patch.object(asgi, "init_db", AsyncMock()) as init,
    ):
        asyncio.run(asgi._handle_lifespan(AsyncMock(return_value={"type": "lifespan.startup"}), send))
        init.assert_not_awaited()
        assert send.await_args.args[0]["type"] == "lifespan.startup.failed"
