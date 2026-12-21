"""Shared fixtures for broiestbot tests."""

import re
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, delete

TEST_USERNAME_PREFIX = "__pytest__"


@pytest.fixture(scope="session", autouse=True)
def disposable_schema(request):
    """Only drop a UUID schema this fixture successfully created."""
    if not request.config.getoption("--mysql"):
        pytest.skip("Requires --mysql")
    # Import only after the root conftest has configured the disposable schema.
    from config import DATABASE_ARGS
    from database import Session, async_engine, engine
    from database.models import Base, Command, Phrase

    name = engine.url.database
    if not re.fullmatch(r"broiestbot_test_[a-f0-9]{32}", name or "") or async_engine.url.database != name:
        pytest.fail("Refusing to run outside the generated test schema")
    admin = create_engine(engine.url.set(database=""), connect_args=DATABASE_ARGS, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {name} CHARACTER SET utf8mb4")
    try:
        Base.metadata.create_all(engine)
        with Session.begin() as db:
            db.add_all([Command(command=":@", type="basic", response="ok"), Phrase(phrase="bro?", response="ok")])
        yield
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.exec_driver_sql(f"DROP DATABASE {name}")
        admin.dispose()


@pytest.fixture(autouse=True)
def cleanup_test_rows(disposable_schema, monkeypatch):
    """Reset only the current run's dedicated chat and user tables."""
    from broiestbot.data.triggers import trigger_cache
    from broiestbot.data.users import _known_users
    from database import Session
    from database.models import Chat, ChatangoUser

    monkeypatch.setattr("broiestbot.data.users.geo.lookup_user_by_ip", lambda ip: None)
    yield
    _known_users.clear()
    trigger_cache.invalidate()
    with Session.begin() as db:
        db.execute(delete(Chat))
        db.execute(delete(ChatangoUser))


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
