"""ASGI entry point — runs the bot inside uvicorn's event loop via lifespan."""

import tracing  # noqa: F401  # isort: skip  # Patches libraries as they're imported, so this must stay the first import.

import asyncio
from typing import List, Optional

from http_client import close_http_session
from logger import LOGGER
from redis_client import close_async_redis

from broiestbot.bot import Bot
from broiestbot.commands import close_redgifs_client
from broiestbot.data.maintenance import run_redis_maintenance
from broiestbot.data.triggers import trigger_cache
from broiestbot.data.usage import flush_http_usage
from clients import llm_client
from config import (
    BOT_RESTART_DELAY,
    CHATANGO_ROOMS,
    CHATANGO_TEST_ROOM,
    CHATANGO_USERS,
    ENVIRONMENT,
)
from database import close_db, init_db

_bot_task: Optional[asyncio.Task] = None
_maintenance_task: Optional[asyncio.Task] = None
_bot: Optional[Bot] = None


async def _run_bot(rooms: List[str]) -> None:
    global _bot
    while True:
        try:
            _bot = Bot(
                username=CHATANGO_USERS["BROIESTBOT"]["USERNAME"],
                password=CHATANGO_USERS["BROIESTBOT"]["PASSWORD"],
                rooms=rooms,
            )
            await _bot.run(forever=True)
            LOGGER.error("Bot exited unexpectedly")
        except Exception:
            LOGGER.exception("Bot failed")
        finally:
            bot, _bot = _bot, None
            if bot is not None:
                # chatango-lib's stop() only schedules disconnects. Await the room shutdown
                # before starting another client or closing the shared command resources.
                joined = list(bot.rooms.values())
                await asyncio.gather(*(room.disconnect() for room in joined), return_exceptions=True)
                bot.end_tasks()
                for room in joined:
                    room.end_tasks()
                await asyncio.gather(bot.task_loop, *bot.tasks, return_exceptions=True)
        await asyncio.sleep(BOT_RESTART_DELAY)


async def app(scope, receive, send) -> None:
    if scope["type"] == "lifespan":
        await _handle_lifespan(receive, send)
    elif scope["type"] == "http":
        await _handle_http(send, scope.get("path") == "/live")


async def _handle_lifespan(receive, send) -> None:
    global _bot_task, _maintenance_task
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            rooms = CHATANGO_ROOMS if ENVIRONMENT == "production" else [CHATANGO_TEST_ROOM]
            LOGGER.info(f'Starting bot in {ENVIRONMENT} mode, joining: {", ".join(rooms)}')
            if not rooms or not all(rooms):
                await send({"type": "lifespan.startup.failed", "message": "Configure a nonempty Chatango room"})
                return
            await init_db()
            await trigger_cache.warm()
            _bot_task = asyncio.create_task(_run_bot(rooms))
            _maintenance_task = asyncio.create_task(run_redis_maintenance())
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            for task in (_bot_task, _maintenance_task):
                if task and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
            await close_http_session()
            await flush_http_usage()
            await close_async_redis()
            await llm_client.close()
            await close_redgifs_client()
            await close_db()
            await send({"type": "lifespan.shutdown.complete"})
            return


async def _handle_http(send, liveness: bool = False) -> None:
    """Report supervisor liveness separately from readiness to answer in a joined room."""
    running = _bot_task is not None and not _bot_task.done()
    ready = (
        running
        and _bot is not None
        and any(room.connected and room.name in _bot.ready_rooms for room in _bot.rooms.values())
    )
    healthy = running if liveness else ready
    await send(
        {
            "type": "http.response.start",
            "status": 200 if healthy else 503,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        }
    )
    await send(
        {
            "type": "http.response.body",
            "body": b"broiestbot is running" if healthy else b"broiestbot is unavailable",
        }
    )
