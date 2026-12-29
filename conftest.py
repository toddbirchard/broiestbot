"""Set test configuration before any of the application modules are imported."""

import os
from uuid import uuid4

import pytest
from ddtrace.trace import tracer
from sqlalchemy.engine import make_url

# Nested conftests can import application modules before pytest_configure runs.
os.environ.update(
    PYTHON_DOTENV_DISABLED="1",
    ENVIRONMENT="test",
    SQLALCHEMY_DATABASE_URI="mysql+pymysql://test:test@127.0.0.1:3306/test",
    CHATGPT_API_KEY="test",
    ANTHROPIC_API_KEY="test",
    PERSIST_CHAT_DATA="false",
    PERSIST_USER_DATA="false",
    # Tests never reach a real Redis; ones that need it install `FakeAsyncRedis` via `fake_async_redis`.
    REDIS_HOST="",
)

# `ddtrace` ships a pytest plugin which loads the tracer before this file runs, too early for `DD_TRACE_ENABLED`.
tracer.enabled = False


def pytest_addoption(parser):
    parser.addoption("--mysql", action="store_true", help="Run integration tests on a disposable MySQL schema")


def pytest_configure(config):
    if config.getoption("--mysql"):
        uri = os.environ.get("TEST_MYSQL_URI")
        if not uri or make_url(uri).drivername != "mysql+pymysql":
            raise pytest.UsageError("--mysql requires TEST_MYSQL_URI using mysql+pymysql")
        # Never use a database supplied in the URL. Create a unique schema for this run.
        url = make_url(uri).set(database="broiestbot_test_" + uuid4().hex)
        os.environ.update(
            SQLALCHEMY_DATABASE_URI=url.render_as_string(hide_password=False),
            PERSIST_CHAT_DATA="true",
            PERSIST_USER_DATA="true",
        )


def pytest_ignore_collect(collection_path, config):
    if collection_path.name == "test_database.py" and not config.getoption("--mysql"):
        return True
    return None


@pytest.fixture
def fake_async_redis(monkeypatch):
    """
    Install an in-memory async Redis as the client every `get_async_redis()` caller receives.

    :returns: tests.fake_redis.FakeAsyncRedis
    """
    import redis_client

    from tests.fake_redis import FakeAsyncRedis

    fake = FakeAsyncRedis()
    monkeypatch.setattr(redis_client, "_client", fake)
    redis_client.reset_redis_failures()
    yield fake
    redis_client.reset_redis_failures()
