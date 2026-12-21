"""`!remindme`: parsing, scheduling, listing, and exactly-once delivery."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from broiestbot.bot import Bot
from broiestbot.commands import reminders
from broiestbot.commands.reminders import (
    create_reminder,
    format_reminder,
    parse_reminder,
    pop_due_reminders,
    reminders_key,
)
from config import (
    REMINDER_KEY_GRACE_DAYS,
    REMINDER_MAX_LENGTH,
    REMINDER_MAX_PER_USER,
)

ROOM = "testroom"
NOW = 1_800_000_000


@pytest.fixture
def redis(fake_async_redis, monkeypatch):
    monkeypatch.setattr(reminders.time, "time", lambda: NOW)
    return fake_async_redis


@pytest.mark.parametrize(
    "args, expected",
    [
        ("2h take the bins out", (7200, "take the bins out")),
        ("1h30m check the oven", (5400, "check the oven")),
        ("in 2 hours to call mom", (7200, "call mom")),
        ("1 day and 3 hours: rent", (97200, "rent")),
        ("10 mins, 30s stretch", (630, "stretch")),
        ("1w", (604800, "")),
        ("2 hot dogs", None),
        ("2 months", None),
        ("tomorrow buy milk", None),
    ],
)
def test_parse_reminder(args, expected):
    assert parse_reminder(args) == expected


def test_create_schedules_a_reminder_in_the_room(redis):
    reply = asyncio.run(create_reminder(ROOM, "alice", "2h take the bins out"))
    assert "remind u in 2h" in reply and "take the bins out" in reply
    [(member, due)] = redis.zsets[reminders_key(ROOM)].items()
    stored = json.loads(member)
    assert due == NOW + 7200
    assert stored["user"] == "alice" and stored["text"] == "take the bins out" and stored["set_at"] == NOW
    assert redis.ttls[reminders_key(ROOM)] == NOW + 7200 + REMINDER_KEY_GRACE_DAYS * 86400


def test_create_escapes_and_truncates_text(redis):
    reply = asyncio.run(create_reminder(ROOM, "alice", "1h <b>" + "x" * 500))
    assert "&lt;b&gt;" in reply
    stored = json.loads(next(iter(redis.zsets[reminders_key(ROOM)])))
    assert len(stored["text"]) == REMINDER_MAX_LENGTH


def test_create_rejects_bad_delays(redis):
    assert "when tho" in asyncio.run(create_reminder(ROOM, "alice", "soon pls"))
    assert "reminders go from" in asyncio.run(create_reminder(ROOM, "alice", "10s too soon"))
    assert "reminders go from" in asyncio.run(create_reminder(ROOM, "alice", "60d too far"))
    assert redis.zsets == {}


def test_create_caps_reminders_per_user(redis):
    for i in range(REMINDER_MAX_PER_USER):
        asyncio.run(create_reminder(ROOM, "alice", f"{i + 1}h thing {i}"))
    assert "already have" in asyncio.run(create_reminder(ROOM, "ALICE", "1h one more"))
    assert "remind u" in asyncio.run(create_reminder(ROOM, "bob", "1h bob's turn"))


def test_no_args_lists_your_pending_reminders(redis):
    asyncio.run(create_reminder(ROOM, "alice", "3h later thing"))
    asyncio.run(create_reminder(ROOM, "alice", "1h sooner thing"))
    asyncio.run(create_reminder(ROOM, "bob", "1h not yours"))
    reply = asyncio.run(create_reminder(ROOM, "alice", None))
    assert reply.index("sooner thing") < reply.index("later thing")
    assert "not yours" not in reply
    assert "no reminders pending" in asyncio.run(create_reminder(ROOM, "carol", ""))


def test_due_reminders_are_claimed_once(redis):
    asyncio.run(create_reminder(ROOM, "alice", "1h first"))
    asyncio.run(create_reminder(ROOM, "alice", "2h second"))
    due = asyncio.run(pop_due_reminders(ROOM, now=NOW + 3600))
    assert [reminder["text"] for reminder, _ in due] == ["first"]
    assert asyncio.run(pop_due_reminders(ROOM, now=NOW + 3600)) == []
    assert len(redis.zsets[reminders_key(ROOM)]) == 1


def test_reminders_are_kept_per_room(redis):
    asyncio.run(create_reminder("otherroom", "alice", "1h elsewhere"))
    assert asyncio.run(pop_due_reminders(ROOM, now=NOW + 7200)) == []


def test_pop_survives_an_outage(redis):
    redis.fail = ConnectionError("down")
    assert asyncio.run(pop_due_reminders(ROOM)) == []


def test_format_reminder_notes_lateness():
    reminder = {"user": "alice", "text": "<bins>", "set_at": NOW}
    on_time = format_reminder(reminder, NOW + 7200, now=NOW + 7210)
    assert "@alice reminder: <b>&lt;bins&gt;</b> (set 2h ago)" in on_time
    assert "late" in format_reminder(reminder, NOW + 7200, now=NOW + 7200 + 3600)


def test_bot_delivers_due_reminders_to_connected_rooms(redis):
    asyncio.run(create_reminder(ROOM, "alice", "1h stretch"))
    redis.zsets[reminders_key(ROOM)] = {member: NOW - 1 for member in redis.zsets[reminders_key(ROOM)]}
    room = SimpleNamespace(name="TestRoom", connected=True, send_message=AsyncMock())
    offline = SimpleNamespace(name="Offline", connected=False, send_message=AsyncMock())
    bot = Bot()
    bot.rooms.update({"testroom": room, "offline": offline})
    asyncio.run(bot._deliver_due_reminders())
    room.send_message.assert_awaited_once()
    assert "stretch" in room.send_message.await_args.args[0]
    offline.send_message.assert_not_awaited()
    assert reminders_key(ROOM) not in redis.zsets


def test_a_failed_send_does_not_stop_other_rooms(redis):
    for name in ("a", "b"):
        redis.zsets[reminders_key(name)] = {json.dumps({"user": "u", "text": name, "set_at": NOW}): NOW - 1}
    broken = SimpleNamespace(name="a", connected=True, send_message=AsyncMock(side_effect=RuntimeError("x")))
    working = SimpleNamespace(name="b", connected=True, send_message=AsyncMock())
    bot = Bot()
    bot.rooms.update({"a": broken, "b": working})
    asyncio.run(bot._deliver_due_reminders())
    working.send_message.assert_awaited_once()


@pytest.mark.parametrize(
    "cmd_type, handler, expected_args",
    [
        ("seen", "seen_user", (ROOM, "alice", "bob")),
        ("yappers", "yappers", (ROOM, "bob")),
        ("remindme", "create_reminder", (ROOM, "alice", "bob")),
        ("apiusage", "api_usage", ()),
    ],
)
def test_create_message_dispatches_redis_commands(monkeypatch, cmd_type, handler, expected_args):
    import broiestbot.bot as bot_module

    stub = AsyncMock(return_value="reply")
    monkeypatch.setattr(bot_module, handler, stub)
    reply = asyncio.run(Bot().create_message(cmd_type, None, args="bob", room_name=ROOM, user_name="alice"))
    assert reply == "reply"
    stub.assert_awaited_once_with(*expected_args)


def test_on_started_starts_one_reminder_loop(monkeypatch):
    async def check():
        bot = Bot()
        started = []
        monkeypatch.setattr(bot, "add_task", lambda coro: started.append(coro) or coro.close())
        await bot.on_started()
        await bot.on_started()
        assert len(started) == 1

    asyncio.run(check())
