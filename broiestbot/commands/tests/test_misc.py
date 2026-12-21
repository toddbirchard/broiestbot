"""Tests for `!420`, which counts down to 4:20 in the requester's own timezone."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from broiestbot.commands.misc import blaze_time_remaining

ROOM = "__pytest_room__"
USER = "__pytest__user1"


def blaze_at(instant: datetime, tz_name: str) -> tuple[str, AsyncMock]:
    """
    Run `!420` with the clock frozen at `instant` and the requester resolved to `tz_name`.

    :param datetime instant: Aware UTC moment the command is sent at.
    :param str tz_name: Timezone the requester resolves to.

    :returns: The reply, and the resolver mock to inspect what it was called with.
    """

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    with (
        patch("broiestbot.commands.misc.datetime", FrozenDatetime),
        patch("broiestbot.commands.misc.get_preferred_timezone", new=AsyncMock(return_value=tz_name)) as resolver,
    ):
        return asyncio.run(blaze_time_remaining(ROOM, USER)), resolver


# 20:00 UTC on Dec 13 is 3pm Eastern, 1pm Mountain and noon Pacific.
AFTERNOON = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)


def test_counts_down_in_the_requesters_timezone():
    eastern, resolver = blaze_at(AFTERNOON, "America/New_York")
    assert "1 hours, 20 minutes, & 00 seconds until 4:20 EST" in eastern
    resolver.assert_awaited_once_with(ROOM, USER)

    assert "3 hours, 20 minutes, & 00 seconds until 4:20 MST" in blaze_at(AFTERNOON, "America/Denver")[0]
    assert "4 hours, 20 minutes, & 00 seconds until 4:20 PST" in blaze_at(AFTERNOON, "America/Los_Angeles")[0]


def test_its_exactly_420_somewhere():
    """23:20:30 UTC is 4:20:30pm Mountain — 4:20 for a Denver user, 6:20pm and long gone in New York."""
    instant = datetime(2026, 12, 13, 23, 20, 30, tzinfo=timezone.utc)
    assert "EXACTLY 420" in blaze_at(instant, "America/Denver")[0]
    assert "EXACTLY 420" not in blaze_at(instant, "America/New_York")[0]


def test_window_closes_after_a_minute_and_rolls_to_tomorrow_morning():
    """4:21pm Eastern: the window has closed, so the next 4:20 is 4:20am tomorrow."""
    instant = datetime(2026, 12, 13, 21, 21, 0, tzinfo=timezone.utc)
    assert "11 hours, 59 minutes, & 00 seconds until 4:20 EST" in blaze_at(instant, "America/New_York")[0]


def test_morning_420_is_the_next_one_before_dawn():
    instant = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)  # 3am Eastern
    assert "1 hours, 20 minutes, & 00 seconds until 4:20 EST" in blaze_at(instant, "America/New_York")[0]


def test_countdown_across_spring_forward_is_real_elapsed_time():
    """
    11pm EST the night before clocks spring forward: 4:20am is 5h20m away on the wall but only 4h20m
    in real time. Building tomorrow's 4:20 with `replace()` on tonight's time kept the EST offset.
    """
    instant = datetime(2027, 3, 14, 4, 0, tzinfo=timezone.utc)  # 11pm EST, Sat Mar 13 2027
    reply = blaze_at(instant, "America/New_York")[0]
    assert "4 hours, 20 minutes, & 00 seconds until 4:20 EDT" in reply


def test_uk_requesters_count_down_to_420_bst_in_summer():
    """The Obi room resolves to Europe/London, so in summer its 4:20 is 15:20 UTC, not 16:20."""
    instant = datetime(2027, 7, 1, 14, 0, tzinfo=timezone.utc)  # 3pm BST
    assert "1 hours, 20 minutes, & 00 seconds until 4:20 BST" in blaze_at(instant, "Europe/London")[0]
    assert "EXACTLY 420" in blaze_at(datetime(2027, 7, 1, 15, 20, 30, tzinfo=timezone.utc), "Europe/London")[0]


def test_stock_uses_daily_fraction_instead_of_year_to_date():
    import asyncio

    from clients.stock import StockChartHandler
    from tests.aiohttp_mocks import FakeResponse, patch_http_session

    quote = {"companyName": "Test", "latestPrice": 10, "ytdChange": 0.7, "changePercent": -0.012}
    with patch_http_session("clients.stock", FakeResponse(json_data=quote)):
        result = asyncio.run(StockChartHandler("token", "https://example.test/").get_price("TEST"))
    assert "-1.20%" in result
