"""Tests for keeping per-message DB writes off the reply path."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError

from broiestbot.bot import Bot
from broiestbot.data import users
from config import CHATANGO_BOT_USERNAME


@pytest.fixture
def bot() -> Bot:
    return Bot(username=CHATANGO_BOT_USERNAME, password="hunter2", rooms=[])


@pytest.fixture
def room() -> MagicMock:
    room = MagicMock()
    room.name = "__pytest_room__"
    room.history = []
    room.send_message = AsyncMock()
    return room


@pytest.fixture
def message() -> MagicMock:
    message = MagicMock()
    message.ip = "203.0.113.1"  # TEST-NET-3, documentation-only range
    message.user = MagicMock()
    message.user.name = "__pytest__user1"
    message.body = "bro?"
    return message


@pytest.fixture(autouse=True)
def forget_known_users():
    users._known_users.clear()
    users._pending_users.clear()
    yield
    users._known_users.clear()
    users._pending_users.clear()


def run_on_message(bot, room, message, persist_chat_logs, persist_user_data=None):
    with (
        patch("broiestbot.bot.check_blacklisted_users", new=AsyncMock(return_value=False)),
        patch("broiestbot.bot.ban_daddy_anons", new=AsyncMock(return_value=False)),
        patch("broiestbot.bot.persist_user_data", new=persist_user_data or AsyncMock()),
        patch("broiestbot.bot.persist_chat_logs", new=persist_chat_logs),
        patch("broiestbot.bot.generate_link_preview", new=AsyncMock(return_value=None)),
        patch("broiestbot.bot._db_fetch_phrase", new=AsyncMock(return_value=MagicMock(response="bro."))),
    ):
        asyncio.run(bot.on_message(room, message))


def test_reply_is_sent_before_the_chat_log_write_finishes(bot, room, message):
    order = []

    async def slow_persist_chat_logs(*_args):
        await asyncio.sleep(0.05)
        order.append("persisted")

    room.send_message.side_effect = lambda *_args, **_kwargs: order.append("replied")
    run_on_message(bot, room, message, slow_persist_chat_logs)

    assert order == ["replied", "persisted"]


def test_on_message_still_waits_for_its_writes(bot, room, message):
    persist_chat_logs = AsyncMock()
    run_on_message(bot, room, message, persist_chat_logs)
    persist_chat_logs.assert_awaited_once_with(
        "__pytest__user1", "__pytest_room__", "bro?", CHATANGO_BOT_USERNAME.lower()
    )


def test_failed_write_neither_blocks_nor_breaks_the_reply(bot, room, message):
    run_on_message(
        bot,
        room,
        message,
        AsyncMock(side_effect=RuntimeError("db down")),
        persist_user_data=AsyncMock(side_effect=RuntimeError("geo down")),
    )
    room.send_message.assert_awaited_once()


# ---------------------------------------------------------------------------
# persist_user_data: remembering who's already saved
# ---------------------------------------------------------------------------


class FakeDb:
    """Records added rows; raises queued errors (e.g. a duplicate-key `IntegrityError`) on add instead."""

    def __init__(self):
        self.added = []
        self.errors = []

    def add(self, row):
        if self.errors:
            raise self.errors.pop(0)
        self.added.append(row)


def duplicate_entry() -> IntegrityError:
    return IntegrityError("INSERT INTO chatango_users ...", {}, Exception("1062 Duplicate entry"))


class FakeSessionMaker:
    def __init__(self):
        self.db = FakeDb()

    @asynccontextmanager
    async def begin(self):
        yield self.db


@pytest.fixture
def user_deps():
    session_maker = FakeSessionMaker()
    geo_lookup = MagicMock(return_value={"city": "Philadelphia"})
    check_existing = AsyncMock(return_value=None)
    with (
        patch.object(users, "PERSIST_USER_DATA", True),
        patch.object(users, "async_session", session_maker),
        patch.object(users.geo, "lookup_user_by_ip", geo_lookup),
        patch.object(users, "_check_existing_user", check_existing),
    ):
        yield session_maker, geo_lookup, check_existing


def persist(user_name: str, ip: str = "203.0.113.1", room: str = "__pytest_room__"):
    user = MagicMock()
    user.name = user_name
    message = MagicMock()
    message.ip = ip
    return users.persist_user_data(room, user, message, "broiestbot")


def test_new_user_is_geolocated_and_saved_once(user_deps):
    session_maker, geo_lookup, check_existing = user_deps
    asyncio.run(persist("__pytest__user1"))
    asyncio.run(persist("__pytest__user1"))

    assert check_existing.await_count == 1
    assert geo_lookup.call_count == 1
    assert len(session_maker.db.added) == 1


def test_existing_user_is_only_queried_once(user_deps):
    session_maker, geo_lookup, check_existing = user_deps
    check_existing.return_value = MagicMock()
    for _ in range(3):
        asyncio.run(persist("__pytest__user1"))

    assert check_existing.await_count == 1
    geo_lookup.assert_not_called()
    assert session_maker.db.added == []


def test_anon_is_saved_once_rather_than_per_message(user_deps):
    session_maker, geo_lookup, _ = user_deps
    for _ in range(3):
        asyncio.run(persist("!anon1234"))

    assert geo_lookup.call_count == 1
    assert len(session_maker.db.added) == 1


def test_new_ip_or_room_is_looked_up_again(user_deps):
    _, _, check_existing = user_deps
    asyncio.run(persist("__pytest__user1"))
    asyncio.run(persist("__pytest__user1", ip="203.0.113.2"))
    asyncio.run(persist("__pytest__user1", room="__pytest_other_room__"))
    assert check_existing.await_count == 3


def test_failed_geo_lookup_is_retried_on_the_next_message(user_deps):
    _, geo_lookup, _ = user_deps
    geo_lookup.return_value = None
    asyncio.run(persist("__pytest__user1"))
    asyncio.run(persist("__pytest__user1"))
    assert geo_lookup.call_count == 2


def test_concurrent_messages_from_a_newcomer_save_them_once(user_deps):
    session_maker, geo_lookup, _ = user_deps

    async def burst():
        await asyncio.gather(*[persist("__pytest__user1") for _ in range(5)])

    asyncio.run(burst())
    assert geo_lookup.call_count == 1
    assert len(session_maker.db.added) == 1


def test_known_users_are_capped(user_deps):
    with patch.object(users, "KNOWN_USERS_CACHE_SIZE", 2):
        for name in ("a", "b", "c"):
            asyncio.run(persist(f"__pytest__{name}"))
    assert list(users._known_users) == [
        ("__pytest__b", "__pytest_room__", "203.0.113.1"),
        ("__pytest__c", "__pytest_room__", "203.0.113.1"),
    ]


# ---------------------------------------------------------------------------
# Anons: Chatango reassigns anon numbers, so `!anon1234` can be different people
# ---------------------------------------------------------------------------


def test_anon_rows_keep_their_timestamp_suffix(user_deps):
    session_maker, _, _ = user_deps
    asyncio.run(persist("!anon1234"))
    (row,) = session_maker.db.added
    assert row.username.startswith("anon1234-") and row.username[len("anon1234-") :].isdigit()


def test_different_anons_sharing_a_number_are_both_saved(user_deps):
    session_maker, geo_lookup, _ = user_deps
    asyncio.run(persist("!anon1234", ip="203.0.113.1"))
    asyncio.run(persist("!anon1234", ip="203.0.113.2"))

    assert geo_lookup.call_count == 2
    assert [row.ip for row in session_maker.db.added] == ["203.0.113.1", "203.0.113.2"]
    assert all(row.username.startswith("anon1234-") for row in session_maker.db.added)


def test_anon_name_collision_is_retried_rather_than_remembered(user_deps):
    """A duplicate on an anon's timestamped name means nothing was saved, so their next message tries again."""
    session_maker, geo_lookup, _ = user_deps
    session_maker.db.errors.append(duplicate_entry())

    asyncio.run(persist("!anon1234"))
    assert session_maker.db.added == []
    assert ("!anon1234", "__pytest_room__", "203.0.113.1") not in users._known_users

    asyncio.run(persist("!anon1234"))
    assert len(session_maker.db.added) == 1
    assert geo_lookup.call_count == 2


def test_registered_user_duplicate_is_remembered(user_deps):
    """A registered user's duplicate means their row exists; retrying would only repeat the failure."""
    session_maker, geo_lookup, _ = user_deps
    session_maker.db.errors.append(duplicate_entry())

    asyncio.run(persist("__pytest__user1"))
    asyncio.run(persist("__pytest__user1"))
    assert geo_lookup.call_count == 1
    assert session_maker.db.added == []
