"""Persist user metadata."""

import asyncio
from collections import OrderedDict
from datetime import datetime
from typing import Optional, Tuple

from chatango import RoomMessage
from chatango.user import User
from logger import LOGGER
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from clients import geo
from config import KNOWN_USERS_CACHE_SIZE, PERSIST_USER_DATA
from database import async_session
from database.models import ChatangoUser

UserKey = Tuple[str, str, str]

# (username, room, IP) keys already known to have a `ChatangoUser` row, oldest first. Without
# it every message from someone with an IP cost an existence query — and anon names never match
# a stored row (those are saved with a timestamp suffix), so every anon message also paid for a
# geo-IP lookup and inserted a fresh row.
_known_users: "OrderedDict[UserKey, None]" = OrderedDict()
_pending_users: set = set()


def _is_known_user(key: UserKey) -> bool:
    if key in _known_users:
        _known_users.move_to_end(key)
        return True
    return False


def _remember_user(key: UserKey) -> None:
    _known_users[key] = None
    _known_users.move_to_end(key)
    while len(_known_users) > KNOWN_USERS_CACHE_SIZE:
        _known_users.popitem(last=False)


async def persist_user_data(room_name: str, user: User, message: RoomMessage, bot_username: str) -> None:
    """
    Persist user metadata.

    :param str room_name: Chatango room.
    :param User user: User responsible for triggering command.
    :param RoomMessage message: User submitted message.
    :param str bot_username: Name of the currently run bot.

    :returns: None
    """
    if not message.ip or not PERSIST_USER_DATA or bot_username not in ("broiestbro", "broiestbot"):
        return
    user_key: UserKey = (user.name.lower(), room_name, message.ip)
    # A burst of messages from a newcomer arrives as concurrent tasks; only the first does the work.
    if _is_known_user(user_key) or user_key in _pending_users:
        return
    _pending_users.add(user_key)
    try:
        await _persist_unknown_user(room_name, user, message, user_key)
    finally:
        _pending_users.discard(user_key)


async def _persist_unknown_user(room_name: str, user: User, message: RoomMessage, user_key: UserKey) -> None:
    """Look a user up in the DB and, if absent, geolocate their IP and save them."""
    existing_user = await _check_existing_user(room_name, user, message)
    if existing_user is not None:
        _remember_user(user_key)
        return
    # Run blocking HTTP call in a thread to avoid stalling the event loop.
    user_data = await asyncio.to_thread(geo.lookup_user_by_ip, message.ip)
    if not user_data:
        return

    user_name = user.name.lower()
    is_anon = "anon" in user_name
    if is_anon:
        # Chatango reassigns anon numbers, so two different anons can share `!anon1234`; the
        # timestamp suffix keeps each one's row distinct.
        user_name = f"{user_name.replace('!anon', 'anon')}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    user_asn_data = user_data.get("asn")
    user_languages = user_data.get("languages")
    user_language_data = user_languages[0] if user_languages else None
    user_currency_data = user_data.get("currency")
    user_threat_data = user_data.get("threat")
    user_timezone_data = user_data.get("time_zone")
    user_carrier_data = user_data.get("carrier")

    try:
        # fmt: off
        async with async_session.begin() as db:
            db.add(
                ChatangoUser(
                    username=user_name,
                    chatango_room=room_name,
                    ip=message.ip,
                    city=user_data.get("city"),
                    region=user_data.get("region"),
                    country_name=user_data.get("country_name"),
                    company=user_data.get("company"),
                    latitude=user_data.get("latitude"),
                    longitude=user_data.get("longitude"),
                    postal=user_data.get("postal"),
                    emoji_flag=user_data.get("emoji_flag"),
                    language=user_language_data.get("name") if user_language_data else None,
                    currency_name=user_currency_data.get("name") if user_currency_data else None,
                    currency_symbol=user_currency_data.get("symbol") if user_currency_data else None,
                    time_zone_name=user_timezone_data.get("name") if user_timezone_data else None,
                    time_zone_abbr=user_timezone_data.get("abbr") if user_timezone_data else None,
                    time_zone_offset=user_timezone_data.get("offset") if user_timezone_data else None,
                    time_zone_is_dst=user_timezone_data.get("is_dst") if user_timezone_data else None,
                    time_zone_current_time=user_timezone_data.get("current_time") if user_timezone_data else None,
                    carrier_name=user_carrier_data.get("name") if user_carrier_data else None,
                    carrier_mnc=user_carrier_data.get("mnc") if user_carrier_data else None,
                    carrier_mcc=user_carrier_data.get("mcc") if user_carrier_data else None,
                    asn_asn=user_asn_data.get("asn") if user_asn_data else None,
                    asn_name=user_asn_data.get("name") if user_asn_data else None,
                    asn_domain=user_asn_data.get("domain") if user_asn_data else None,
                    asn_route=user_asn_data.get("route") if user_asn_data else None,
                    asn_type=user_asn_data.get("type") if user_asn_data else None,
                    is_tor=user_threat_data.get("is_tor") if user_threat_data else None,
                    is_proxy=user_threat_data.get("is_proxy") if user_threat_data else None,
                    is_known_attacker=user_threat_data.get("is_known_attacker") if user_threat_data else None,
                    is_threat=user_threat_data.get("is_threat") if user_threat_data else None,
                    created_at=datetime.now(),
                )
            )
        # fmt: on
        _remember_user(user_key)
    except IntegrityError as e:
        # A registered user's duplicate means their row already exists, so stop retrying. An anon's
        # means its timestamped name collided with another anon sharing the number in the same
        # second — nothing of theirs was saved, so leave them unknown and retry on their next
        # message, under a fresh timestamp, as before.
        if not is_anon:
            _remember_user(user_key)
        LOGGER.warning(f"Duplicate user entry for {user.name}: {e}")
    except SQLAlchemyError as e:
        LOGGER.exception(f"SQLAlchemyError while persisting data for user {user.name}: {e}")
    except Exception as e:
        LOGGER.exception(f"Unexpected error while saving data for {user.name}: {e}")


async def _check_existing_user(room_name: str, user: User, message: RoomMessage) -> Optional[ChatangoUser]:
    """Return existing user record if one exists for this room and IP, else None."""
    async with async_session() as db:
        result = await db.execute(
            select(ChatangoUser).where(
                ChatangoUser.username == user.name.lower(),
                ChatangoUser.chatango_room == room_name,
                ChatangoUser.ip == message.ip,
            )
        )
        return result.scalars().first()
