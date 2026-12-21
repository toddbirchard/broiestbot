"""`!seen` & `!yappers`, and the per-message activity recording behind them."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytz
import redis_client

from broiestbot.commands import activity
from broiestbot.commands.activity import format_elapsed, seen_user, yappers
from broiestbot.data.activity import (
    activity_day,
    record_activity,
    seen_key,
    yappers_key,
)
from config import SEEN_TTL, YAPPERS_RETENTION_DAYS

ROOM = "testroom"
BOT = "broiestbot"


def user(name: str, anon: bool = False) -> SimpleNamespace:
    return SimpleNamespace(name=name, isanon=anon)


def record(name: str, body: str, room: str = ROOM, anon: bool = False) -> None:
    asyncio.run(record_activity(room, user(name, anon), body, BOT))


def test_a_message_updates_last_seen_and_todays_count(fake_async_redis):
    record("Alice", "  hello   there  ")
    seen = fake_async_redis.hashes[seen_key(ROOM, "alice")]
    assert seen["msg"] == "hello there"
    assert fake_async_redis.ttls[seen_key(ROOM, "alice")] == SEEN_TTL
    key = yappers_key(ROOM, activity_day())
    assert fake_async_redis.zsets[key] == {"alice": 1.0}
    assert fake_async_redis.ttls[key] == YAPPERS_RETENTION_DAYS * 86400


def test_commands_update_last_seen_but_are_not_chatter(fake_async_redis):
    record("alice", "!seen bob")
    assert fake_async_redis.hashes[seen_key(ROOM, "alice")]["msg"] == "!seen bob"
    assert fake_async_redis.zsets == {}


def test_anons_and_bots_are_not_tracked(fake_async_redis):
    record("!anon1234", "hi", anon=True)
    record("ACLEEBOT", "beep")
    record(BOT, "boop")
    assert fake_async_redis.hashes == {} and fake_async_redis.zsets == {}


def test_recording_survives_an_outage(fake_async_redis):
    fake_async_redis.fail = ConnectionError("down")
    record("alice", "hello")
    assert redis_client.get_async_redis() is None


def test_seen_reports_the_last_message_in_this_room_only(fake_async_redis, monkeypatch):
    monkeypatch.setattr(activity.time, "time", lambda: 10_000)
    fake_async_redis.hashes[seen_key(ROOM, "bob")] = {"at": str(10_000 - 3 * 3600 - 120), "msg": "brb <lunch>"}
    fake_async_redis.hashes[seen_key("otherroom", "carol")] = {"at": "9000", "msg": "secret"}
    reply = asyncio.run(seen_user(ROOM, "alice", "@Bob"))
    assert "<b>bob</b> was last seen 3h 2m ago" in reply
    assert "brb &lt;lunch&gt;" in reply
    assert "haven't seen" in asyncio.run(seen_user(ROOM, "alice", "carol"))


def test_seen_handles_no_target_and_yourself(fake_async_redis):
    assert "seen who" in asyncio.run(seen_user(ROOM, "alice", None))
    assert "right here" in asyncio.run(seen_user(ROOM, "alice", "ALICE"))


def test_seen_without_redis(monkeypatch):
    monkeypatch.setattr(redis_client, "_client", None)
    monkeypatch.setattr(redis_client, "REDIS_HOST", "")
    assert "offline" in asyncio.run(seen_user(ROOM, "alice", "bob"))


def test_yappers_ranks_today(fake_async_redis):
    for name, count in (("alice", 3), ("bob", 5), ("carol", 3)):
        for _ in range(count):
            record(name, "words")
    reply = asyncio.run(yappers(ROOM, None))
    assert "today" in reply and "11 msgs" in reply
    assert reply.index("bob: 5") < reply.index("alice: 3") < reply.index("carol: 3")


def test_yappers_week_sums_the_last_seven_days(fake_async_redis):
    fake_async_redis.zsets[yappers_key(ROOM, activity_day(days_ago=0))] = {"alice": 2.0}
    fake_async_redis.zsets[yappers_key(ROOM, activity_day(days_ago=6))] = {"alice": 4.0, "bob": 1.0}
    fake_async_redis.zsets[yappers_key(ROOM, activity_day(days_ago=7))] = {"bob": 100.0}
    reply = asyncio.run(yappers(ROOM, "week"))
    assert "last 7 days" in reply
    assert "alice: 6" in reply and "bob: 1" in reply


def test_yappers_when_nobody_talked(fake_async_redis):
    assert "nobody" in asyncio.run(yappers(ROOM, None))


def test_activity_days_are_us_eastern():
    late_night_utc = datetime(2026, 12, 22, 3, 0, tzinfo=pytz.utc)
    assert activity_day(late_night_utc) == "2026-12-21"
    assert activity_day(late_night_utc, days_ago=1) == "2026-12-20"


def test_format_elapsed():
    assert format_elapsed(30) == "<1m"
    assert format_elapsed(125) == "2m"
    assert format_elapsed(3 * 3600 + 61) == "3h 1m"
    assert format_elapsed(2 * 86400 + 4 * 3600 + 59) == "2d 4h"
