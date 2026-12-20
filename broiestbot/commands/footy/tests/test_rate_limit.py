"""Tests for footy requests staying under API-Football's per-second limit, and surviving it."""

import asyncio
import time
from unittest.mock import patch

from broiestbot.commands.footy import liveodds, util
from broiestbot.commands.footy.live import fetch_live_fixtures
from broiestbot.commands.footy.liveodds import fetch_live_odds_per_fixture
from broiestbot.commands.footy.util import (
    FootyRequestLimiter,
    footy_rate_limited,
    footy_request_limiter,
    gather_limited,
)
from tests.aiohttp_mocks import FakeResponse, patch_http_session

RAPIDAPI_429 = FakeResponse(status=429, json_data={"message": "You have exceeded the rate limit per second"})
API_SPORTS_RATE_LIMIT = FakeResponse(
    json_data={"errors": {"rateLimit": "Too many requests. Your rate limit is 5 requests per second."}, "response": []}
)


def test_limiter_paces_request_starts(monkeypatch):
    """Requests through one limiter start no faster than `FOOTY_MAX_REQUESTS_PER_SECOND`."""
    monkeypatch.setattr(util, "FOOTY_MAX_REQUESTS_PER_SECOND", 50)
    starts = []

    async def request():
        starts.append(time.monotonic())

    async def run():
        await gather_limited(footy_request_limiter(), (request() for _ in range(6)))

    asyncio.run(run())

    gaps = [later - earlier for earlier, later in zip(starts, starts[1:])]
    assert len(starts) == 6
    assert min(gaps) >= 1 / 50 * 0.9  # allow for timer granularity


def test_pacing_is_shared_across_limiters(monkeypatch):
    """Two commands running at once share one per-second budget, not one each."""
    monkeypatch.setattr(util, "FOOTY_MAX_REQUESTS_PER_SECOND", 50)
    starts = []

    async def request():
        starts.append(time.monotonic())

    async def run():
        await asyncio.gather(
            gather_limited(footy_request_limiter(), (request() for _ in range(3))),
            gather_limited(footy_request_limiter(), (request() for _ in range(3))),
        )

    started = time.monotonic()
    asyncio.run(run())

    assert len(starts) == 6
    assert max(starts) - started >= 5 / 50 * 0.9


def test_cancelled_pacing_wait_releases_the_slot(monkeypatch):
    """A request cancelled while waiting for its pacing slot doesn't leak a concurrency slot."""
    monkeypatch.setattr(util, "FOOTY_MAX_REQUESTS_PER_SECOND", 1)

    async def run():
        limiter = FootyRequestLimiter(1)
        await limiter.acquire()  # first slot is immediate
        limiter.release()
        waiter = asyncio.create_task(limiter.acquire())  # second waits ~1s for its slot
        await asyncio.sleep(0.01)
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        return limiter.locked()

    assert asyncio.run(run()) is False


def test_rate_limited_detects_both_shapes():
    assert footy_rate_limited(429, None)
    assert footy_rate_limited(200, {"errors": {"rateLimit": "Too many requests"}, "response": []})
    assert not footy_rate_limited(200, {"errors": [], "response": []})
    assert not footy_rate_limited(200, {"errors": {"token": "bad key"}, "response": []})


def test_live_fixtures_retry_once_after_a_429(live_fixture):
    """A RapidAPI 429 is retried, rather than read as "no live fixtures"."""
    with patch_http_session(
        "broiestbot.commands.footy.live", RAPIDAPI_429, FakeResponse(json_data={"response": [live_fixture]})
    ):
        result = asyncio.run(fetch_live_fixtures(1))

    assert result == [live_fixture]


def test_live_odds_retry_once_after_an_api_sports_rate_limit(live_odds_response_fixture):
    """API-Sports' 200-with-`errors.rateLimit` reply is retried too."""
    with patch_http_session(
        "broiestbot.commands.footy.liveodds",
        API_SPORTS_RATE_LIMIT,
        FakeResponse(json_data={"response": live_odds_response_fixture}),
    ):
        result = asyncio.run(fetch_live_odds_per_fixture(1489392))

    assert result == live_odds_response_fixture


def test_live_fixtures_give_up_after_two_rate_limits():
    """A request still refused on retry is a failure (None), not an empty fixture list."""
    with patch_http_session("broiestbot.commands.footy.live", RAPIDAPI_429, RAPIDAPI_429):
        result = asyncio.run(fetch_live_fixtures(1))

    assert result is None


def test_other_api_errors_are_failures_not_empty_lists():
    """A 200 carrying any other API error (spent quota, bad key) is reported as a failure."""
    refused = FakeResponse(json_data={"errors": {"requests": "You have reached the request limit"}, "response": []})
    with patch_http_session("broiestbot.commands.footy.liveodds", refused):
        result = asyncio.run(fetch_live_odds_per_fixture(1489392))

    assert result is None


def test_live_odds_survive_a_burst_of_refusals(live_fixture, live_odds_response_fixture):
    """
    The regression: concurrent fan-out got requests refused and `!liveodds` replied "No live odds".
    With every first attempt refused, the command still reaches the odds on retry.
    """
    fixtures_ok = FakeResponse(json_data={"response": [live_fixture]})
    odds_ok = FakeResponse(json_data={"response": live_odds_response_fixture})
    with (
        patch.object(liveodds, "FOOTY_LIVE_ODDS_LEAGUES", {"WORLD CUP": 1}),
        patch("broiestbot.commands.footy.live.filter_league_fixtures", side_effect=lambda fixtures, _id: fixtures),
        patch_http_session("broiestbot.commands.footy.live", RAPIDAPI_429, fixtures_ok),
        patch_http_session("broiestbot.commands.footy.liveodds", API_SPORTS_RATE_LIMIT, odds_ok),
    ):
        result = asyncio.run(liveodds.footy_live_odds("user"))

    assert "WORLD CUP" in result
    assert "Portugal 1 @ United States 1" in result
    assert "3.20" in result and "2.25" in result
