"""Tests for the shared timezone resolver, `broiestbot.data.timezones.get_preferred_timezone`."""

import asyncio
from typing import Optional, Tuple
from unittest.mock import AsyncMock, patch

from broiestbot.data.timezones import DEFAULT_TIMEZONE, get_preferred_timezone

ROOM = "__pytest_room__"
OBI_ROOM = "__obi_room__"


def resolve(room: str, username: str, stored_tz: Optional[str] = "America/New_York") -> Tuple[str, AsyncMock]:
    """
    Resolve a user's timezone with the config lists and their stored geo-IP timezone faked.

    :param str room: Chatango room the command came from.
    :param str username: Chatango user who sent it.
    :param Optional[str] stored_tz: Timezone the database holds for the user, if any.

    :returns: The resolved timezone name, and the lookup mock to count database round trips.
    """
    with (
        patch("broiestbot.data.timezones.US_MOUNTAIN_TIME_USERS", ["mountainuser"]),
        patch("broiestbot.data.timezones.US_PACIFIC_TIME_USERS", ["pacificuser"]),
        patch("broiestbot.data.timezones.METRIC_SYSTEM_USERS", ["metricuser"]),
        patch("broiestbot.data.timezones.CHATANGO_OBI_ROOM", OBI_ROOM),
        patch(
            "broiestbot.data.timezones.lookup_user_preferred_timezone",
            new=AsyncMock(return_value=stored_tz),
        ) as lookup,
    ):
        return asyncio.run(get_preferred_timezone(room, username)), lookup


def test_mountain_time_user_gets_denver_without_a_lookup():
    tz_name, lookup = resolve(ROOM, "mountainuser")
    assert tz_name == "America/Denver"
    assert lookup.await_count == 0


def test_pacific_time_user_gets_los_angeles_without_a_lookup():
    tz_name, lookup = resolve(ROOM, "pacificuser")
    assert tz_name == "America/Los_Angeles"
    assert lookup.await_count == 0


def test_pinned_user_overrides_a_wrong_geo_ip_timezone():
    """A VPN can put a west coast user's stored timezone anywhere; the pinned list wins."""
    assert resolve(ROOM, "pacificuser", stored_tz="Europe/Amsterdam")[0] == "America/Los_Angeles"


def test_pinned_user_keeps_their_clock_in_the_uk_room():
    assert resolve(OBI_ROOM, "someoneelse")[0] == "Europe/London"
    assert resolve(OBI_ROOM, "mountainuser")[0] == "America/Denver"


def test_obi_room_and_metric_users_get_uk_local_time_not_utc():
    """UTC is an hour behind London all summer; these users live by GMT/BST."""
    tz_name, lookup = resolve(ROOM, "metricuser")
    assert tz_name == "Europe/London"
    assert lookup.await_count == 0
    assert resolve(OBI_ROOM, "anon1234")[0] == "Europe/London"


def test_stored_geo_ip_timezone_is_used_for_everyone_else():
    tz_name, lookup = resolve(ROOM, "someoneelse", stored_tz="America/Chicago")
    assert tz_name == "America/Chicago"
    assert lookup.await_count == 1


def test_anons_skip_the_lookup_and_get_the_default():
    tz_name, lookup = resolve(ROOM, "anon1234", stored_tz="America/Chicago")
    assert tz_name == DEFAULT_TIMEZONE == "America/New_York"
    assert lookup.await_count == 0


def test_user_with_no_stored_timezone_gets_the_default():
    assert resolve(ROOM, "someoneelse", stored_tz=None)[0] == DEFAULT_TIMEZONE
