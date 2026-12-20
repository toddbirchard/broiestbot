"""Tests for the in-memory `commands` & `phrases` cache which replaced a DB query per message."""

import asyncio
from unittest.mock import patch

import pytest

from broiestbot.data.triggers import (
    CachedCommand,
    CachedPhrase,
    TriggerCache,
    collation_key,
)


class FakeLoader:
    """Serves canned tables, counting reads; a queued exception is raised once instead."""

    def __init__(self, commands=None, phrases=None):
        self.commands = commands or {}
        self.phrases = phrases or {}
        self.calls = 0
        self.fail_with = None

    async def __call__(self):
        self.calls += 1
        await asyncio.sleep(0)  # yield, so concurrent lookups genuinely overlap
        if self.fail_with is not None:
            error, self.fail_with = self.fail_with, None
            raise error
        return (
            {
                collation_key(name): CachedCommand(name, kind, response)
                for name, (kind, response) in self.commands.items()
            },
            {collation_key(text): CachedPhrase(text, response) for text, response in self.phrases.items()},
        )


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    clock = Clock()
    with patch("broiestbot.data.triggers.monotonic", clock):
        yield clock


@pytest.fixture
def loader():
    return FakeLoader(commands={"epltable": ("epltable", None), ":@": ("basic", ":@ reply")}, phrases={"bro?": "bro."})


def test_command_and_phrase_hits(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    command = asyncio.run(cache.command("epltable"))
    phrase = asyncio.run(cache.phrase("bro?"))

    assert command == CachedCommand("epltable", "epltable", None)
    assert phrase.response == "bro."
    assert asyncio.run(cache.command("__missing__")) is None
    assert asyncio.run(cache.phrase("__missing__")) is None


@pytest.mark.parametrize("typed", ["EPLTABLE", "EplTable", "éPLtáble"])
def test_lookup_ignores_case_and_accents_like_the_db_collation(loader, clock, typed):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    assert asyncio.run(cache.command(typed)).command == "epltable"


def test_tables_are_read_once_per_ttl(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    for _ in range(5):
        asyncio.run(cache.phrase("bro?"))
    assert loader.calls == 1

    clock.now += 61
    asyncio.run(cache.phrase("bro?"))
    assert loader.calls == 2


def test_new_rows_appear_after_the_ttl(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    assert asyncio.run(cache.command("newcmd")) is None

    loader.commands["newcmd"] = ("basic", "hi")
    clock.now += 61
    assert asyncio.run(cache.command("newcmd")).response == "hi"


def test_invalidate_forces_a_reload(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    asyncio.run(cache.command("epltable"))
    cache.invalidate()
    asyncio.run(cache.command("epltable"))
    assert loader.calls == 2


def test_failed_refresh_keeps_serving_the_last_snapshot(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    asyncio.run(cache.command("epltable"))

    loader.fail_with = ConnectionError("db down")
    clock.now += 61
    assert asyncio.run(cache.command("epltable")) is not None
    assert loader.calls == 2

    # Not retried on every message, only once the retry delay lapses.
    clock.now += 5
    asyncio.run(cache.command("epltable"))
    assert loader.calls == 2
    clock.now += 6
    asyncio.run(cache.command("epltable"))
    assert loader.calls == 3


def test_failed_initial_load_answers_nothing_then_recovers(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)
    loader.fail_with = ConnectionError("db down")

    assert asyncio.run(cache.command("epltable")) is None
    clock.now += 11
    assert asyncio.run(cache.command("epltable")) is not None


def test_concurrent_lookups_share_one_load(loader, clock):
    cache = TriggerCache(loader, ttl=60, retry_delay=10)

    async def burst():
        return await asyncio.gather(*[cache.phrase("bro?") for _ in range(20)])

    results = asyncio.run(burst())
    assert all(result is not None for result in results)
    assert loader.calls == 1


def test_cache_survives_being_used_from_several_event_loops(loader, clock):
    """Each `asyncio.run` gets a fresh loop; the lock must not stay bound to a dead one."""
    cache = TriggerCache(loader, ttl=0, retry_delay=0)

    async def burst():
        return await asyncio.gather(*[cache.command("epltable") for _ in range(3)])

    asyncio.run(burst())
    asyncio.run(burst())
