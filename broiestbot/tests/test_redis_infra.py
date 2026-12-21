"""Async Redis groundwork: circuit breaker, shared cache tier, HTTP usage counts & maintenance."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import http_client
import pytest
import redis_client
from yarl import URL

from broiestbot.commands.apiusage import api_usage
from broiestbot.commands.combat import mma
from broiestbot.commands.sumo import records
from broiestbot.data import usage
from broiestbot.data.maintenance import redis_maintenance_tick
from broiestbot.data.shared_cache import CACHE_PREFIX, cache_get, cache_set
from config import (
    REDIS_CACHE_MAX_VALUE_BYTES,
    REDIS_HEARTBEAT_KEY,
    REDIS_MAINTENANCE_INTERVAL,
)


@pytest.fixture(autouse=True)
def clear_usage():
    usage._unflushed.clear()
    yield
    usage._unflushed.clear()


def test_unconfigured_redis_is_skipped(monkeypatch):
    monkeypatch.setattr(redis_client, "_client", None)
    monkeypatch.setattr(redis_client, "REDIS_HOST", "")
    assert redis_client.get_async_redis() is None
    assert asyncio.run(cache_get("anything")) is None
    asyncio.run(cache_set("anything", 1, 60))


def test_a_failure_pauses_redis_until_the_cooldown_passes(fake_async_redis, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(redis_client.time, "monotonic", lambda: clock[0])
    fake_async_redis.fail = ConnectionError("down")
    assert asyncio.run(cache_get("key")) is None
    assert redis_client.get_async_redis() is None
    fake_async_redis.fail = None
    clock[0] += redis_client.REDIS_FAILURE_COOLDOWN + 1
    assert redis_client.get_async_redis() is fake_async_redis


def test_cache_round_trips_json_with_its_remaining_ttl(fake_async_redis):
    asyncio.run(cache_set("thing", {"a": [1, 2]}, 300))
    assert fake_async_redis.ttls[CACHE_PREFIX + "thing"] == 300
    assert asyncio.run(cache_get("thing")) == ({"a": [1, 2]}, 300)
    assert asyncio.run(cache_get("missing")) is None


def test_cache_skips_oversized_and_unserializable_values(fake_async_redis):
    asyncio.run(cache_set("big", "x" * (REDIS_CACHE_MAX_VALUE_BYTES + 1), 60))
    asyncio.run(cache_set("odd", {1, 2}, 60))
    assert fake_async_redis.strings == {}


def test_cache_treats_unreadable_entries_as_a_miss(fake_async_redis):
    fake_async_redis.strings[CACHE_PREFIX + "bad"] = "{not json"
    fake_async_redis.ttls[CACHE_PREFIX + "bad"] = 60
    assert asyncio.run(cache_get("bad")) is None


def test_http_requests_are_counted_by_the_session_trace_hook():
    params = SimpleNamespace(url=URL("https://API-Football-v1.p.rapidapi.com/v3/fixtures"))
    asyncio.run(http_client._count_request(None, None, params))
    assert usage._unflushed == {(usage.usage_day(), "api-football-v1.p.rapidapi.com"): 1}


def test_usage_flushes_into_a_daily_hash_and_reads_back(fake_async_redis):
    usage.count_http_request("sumo-api.com")
    usage.count_http_request("sumo-api.com")
    assert asyncio.run(usage.flush_http_usage()) is True
    day = usage.usage_day()
    assert fake_async_redis.hashes[usage.USAGE_KEY_PREFIX + day] == {"sumo-api.com": "2"}
    assert fake_async_redis.ttls[usage.USAGE_KEY_PREFIX + day] == usage.HTTP_USAGE_RETENTION_DAYS * 86400
    usage.count_http_request("v1.mma.api-sports.io")
    assert asyncio.run(usage.http_usage(day)) == {"sumo-api.com": 2, "v1.mma.api-sports.io": 1}


def test_a_failed_flush_keeps_the_counts(fake_async_redis):
    usage.count_http_request("sumo-api.com")
    fake_async_redis.fail = ConnectionError("down")
    assert asyncio.run(usage.flush_http_usage()) is False
    assert sum(usage._unflushed.values()) == 1


def test_usage_days_are_utc():
    evening_eastern = datetime(2026, 12, 21, 20, 30, tzinfo=ZoneInfo("America/New_York"))
    assert usage.usage_day(evening_eastern) == "2026-12-22"


def test_apiusage_lists_hosts_busiest_first_with_labels(fake_async_redis):
    for _ in range(3):
        usage.count_http_request("api-football-v1.p.rapidapi.com")
    usage.count_http_request("example.com")
    reply = asyncio.run(api_usage())
    assert reply.index("API-Football: 3") < reply.index("example.com: 1")
    assert "4 total" in reply


def test_apiusage_without_redis(monkeypatch):
    monkeypatch.setattr(redis_client, "_client", None)
    monkeypatch.setattr(redis_client, "REDIS_HOST", "")
    assert "offline" in asyncio.run(api_usage())


def test_maintenance_writes_a_heartbeat_and_flushes(fake_async_redis):
    usage.count_http_request("sumo-api.com")
    asyncio.run(redis_maintenance_tick())
    assert REDIS_HEARTBEAT_KEY in fake_async_redis.strings
    assert fake_async_redis.ttls[REDIS_HEARTBEAT_KEY] == REDIS_MAINTENANCE_INTERVAL * 3
    assert not usage._unflushed


def test_maintenance_survives_an_outage(fake_async_redis):
    fake_async_redis.fail = ConnectionError("down")
    asyncio.run(redis_maintenance_tick())


def test_close_async_redis(fake_async_redis):
    asyncio.run(redis_client.close_async_redis())
    assert fake_async_redis.calls[-1] == "aclose"
    assert redis_client._client is None


# Shared second tier on the quota-sensitive caches ------------------------------------------


def test_mma_season_is_served_from_redis_after_a_restart(fake_async_redis, monkeypatch):
    mma._SEASON_CACHE.clear()
    fights = [{"id": 1, "slug": "UFC 400"}]
    fake_async_redis.strings[CACHE_PREFIX + "mma:season:2026"] = json.dumps(fights)
    fake_async_redis.ttls[CACHE_PREFIX + "mma:season:2026"] = 120

    async def no_request(*args):
        raise AssertionError("should not hit the API")

    monkeypatch.setattr(mma, "_get_json", no_request)
    try:
        assert asyncio.run(mma.fetch_season_fights(2026)) == fights
        assert 2026 in mma._SEASON_CACHE
    finally:
        mma._SEASON_CACHE.clear()


def test_mma_season_fetch_is_written_to_redis(fake_async_redis, monkeypatch):
    mma._SEASON_CACHE.clear()

    async def fetched(*args):
        return {"response": [{"id": 2}]}

    monkeypatch.setattr(mma, "_get_json", fetched)
    try:
        asyncio.run(mma.fetch_season_fights(2025))
    finally:
        mma._SEASON_CACHE.clear()
    assert json.loads(fake_async_redis.strings[CACHE_PREFIX + "mma:season:2025"]) == [{"id": 2}]
    assert fake_async_redis.ttls[CACHE_PREFIX + "mma:season:2025"] == mma.MMA_CACHE_TTL


def test_last_basho_records_restore_int_rikishi_ids(fake_async_redis, monkeypatch):
    records._LAST_BASHO_RECORDS_CACHE.clear()
    previous = records._previous_basho_id("202611")
    key = CACHE_PREFIX + f"sumo:basho-records:{previous}"
    fake_async_redis.strings[key] = json.dumps({"19": {"wins": 9, "losses": 6, "absences": 0}})
    fake_async_redis.ttls[key] = 60
    try:
        restored = asyncio.run(records.fetch_last_basho_records("202611"))
    finally:
        records._LAST_BASHO_RECORDS_CACHE.clear()
    assert restored == {19: {"wins": 9, "losses": 6, "absences": 0}}
