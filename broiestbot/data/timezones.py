"""Resolve which timezone a Chatango user should see times in.

Shared by every command which shows a user a clock time or a countdown to one: footy fixture
start times, `!420`, and anything else that should read in the requester's own timezone rather
than the server's.
"""

from typing import Optional

from sqlalchemy import select

from config import (
    CHATANGO_OBI_ROOM,
    METRIC_SYSTEM_USERS,
    TIMEZONE_UK,
    TIMEZONE_US_MOUNTAIN,
    TIMEZONE_US_PACIFIC,
    US_MOUNTAIN_TIME_USERS,
    US_PACIFIC_TIME_USERS,
)
from database import async_session
from database.models import ChatangoUser

#: Timezone for anyone no rule below places elsewhere: anons, users with no stored geo-IP row, and
#: every user in a room where the bot isn't a moderator (Chatango only discloses IPs to mods).
DEFAULT_TIMEZONE = "America/New_York"


async def lookup_user_preferred_timezone(username: str) -> Optional[str]:
    """
    Lookup user to determine preferred timezone.

    :param str username: Chatango username.

    :returns: Optional[str]
    """
    async with async_session() as db:
        return await db.scalar(
            select(ChatangoUser.time_zone_name)
            .where(
                ChatangoUser.username == username, ChatangoUser.ip.isnot(None), ChatangoUser.time_zone_name.isnot(None)
            )
            .order_by(ChatangoUser.created_at.desc(), ChatangoUser.id.desc())
            .limit(1)
        )


async def get_preferred_timezone(room: str, username: str) -> str:
    """
    Resolve the IANA timezone name a user should see times in.

    Precedence, first match wins:

    1. Users pinned to a US timezone by config (`US_PACIFIC_TIME_USERS` / `US_MOUNTAIN_TIME_USERS`).
       They've been placed explicitly, so they keep their own clock even in the UK-default Obi room,
       and a VPN can't move them.
    2. The Obi room and `METRIC_SYSTEM_USERS` get UK local time (`Europe/London`, so BST in summer).
    3. The geo-IP timezone stored for a (non-anon) user, which costs a database round trip.
    4. `DEFAULT_TIMEZONE` (US Eastern).

    :param str room: Chatango room which triggered the command.
    :param str username: Chatango user who triggered the command.

    :returns: str
    """
    if username in US_PACIFIC_TIME_USERS:
        return TIMEZONE_US_PACIFIC
    if username in US_MOUNTAIN_TIME_USERS:
        return TIMEZONE_US_MOUNTAIN
    if room == CHATANGO_OBI_ROOM or username in METRIC_SYSTEM_USERS:
        return TIMEZONE_UK
    if "anon" not in username:
        tz_string = await lookup_user_preferred_timezone(username)
        if tz_string:
            return tz_string
    return DEFAULT_TIMEZONE
