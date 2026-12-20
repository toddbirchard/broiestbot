"""Shared fixtures for broiestbot tests."""

import asyncio
from unittest.mock import MagicMock

import pytest
from sqlalchemy import delete

from broiestbot.data.triggers import trigger_cache
from broiestbot.data.users import _known_users
from database import Session, async_session
from database.models import Chat, ChatangoUser

TEST_USERNAME_PREFIX = "__pytest__"


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
def cleanup_test_rows():
    """Remove any test rows written during a test, and forget them in the in-process caches."""
    yield
    _known_users.clear()
    trigger_cache.invalidate()
    with Session() as db:
        db.execute(delete(Chat).where(Chat.username.like(f"{TEST_USERNAME_PREFIX}%")))
        db.execute(delete(ChatangoUser).where(ChatangoUser.username.like(f"{TEST_USERNAME_PREFIX}%")))
        db.commit()


@pytest.fixture
def mock_user():
    user = MagicMock()
    user.name = f"{TEST_USERNAME_PREFIX}user1"
    return user


@pytest.fixture
def mock_message(mock_user):
    message = MagicMock()
    message.ip = "203.0.113.1"  # TEST-NET-3, documentation-only range
    message.body = "test message"
    message.user = mock_user
    return message
