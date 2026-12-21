from typing import Any, Dict, List, Optional, Tuple

import pytest

from config import CHATANGO_BOTS


class FakePipeline:
    """Queues commands and runs them back-to-back on `execute`, as a `MULTI`/`EXEC` block would."""

    def __init__(self, redis: "FakeRedis"):
        self._redis = redis
        self._watched = (None, None)
        self._calls: List[Tuple[str, tuple, dict]] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._calls.clear()

    def watch(self, key):
        self._watched = key, self._redis.get(key)

    def get(self, key):
        return self._redis.get(key)

    def multi(self):
        pass

    def __getattr__(self, name: str):
        def queue(*args, **kwargs) -> "FakePipeline":
            self._calls.append((name, args, kwargs))
            return self

        return queue

    def execute(self) -> List[Any]:
        from redis.exceptions import WatchError

        key, value = self._watched
        if key and self._redis.get(key) != value:
            self._calls.clear()
            raise WatchError()
        results = [getattr(self._redis, name)(*args, **kwargs) for name, args, kwargs in self._calls]
        self._calls = []
        return results


class FakeRedis:
    """Minimal in-memory Redis stand-in (mirrors `decode_responses=True` semantics)."""

    def __init__(self):
        # Hashes and plain string keys live apart, as Redis would refuse a type mismatch anyway.
        self.store: Dict[str, Dict[str, str]] = {}
        self.strings: Dict[str, str] = {}
        # Last TTL set per key. Nothing expires on its own; tests assert on the TTL instead.
        self.ttls: Dict[str, int] = {}

    def hincrby(self, name: str, key: str, amount: int = 1) -> int:
        values = self.store.setdefault(name, {})
        values[key] = str(int(values.get(key, "0")) + amount)
        return int(values[key])

    def expireat(self, name: str, deadline: int) -> bool:
        return self.expire(name, deadline)

    def expire(self, name: str, seconds: int) -> bool:
        exists = name in self.store or name in self.strings
        if exists:
            self.ttls[name] = seconds
        return exists

    def set(self, name: str, value: Any, nx: bool = False, ex: Optional[int] = None) -> Optional[bool]:
        if nx and name in self.strings:
            return None
        self.strings[name] = str(value)
        if ex is not None:
            self.ttls[name] = ex
        return True

    def get(self, name: str) -> Optional[str]:
        return self.strings.get(name)

    def delete(self, *names: str) -> int:
        deleted = 0
        for name in names:
            found = self.store.pop(name, None) is not None
            found = (self.strings.pop(name, None) is not None) or found
            self.ttls.pop(name, None)
            deleted += found
        return deleted

    def hsetnx(self, name: str, key: str, value: str) -> int:
        values = self.store.setdefault(name, {})
        if key in values:
            return 0
        values[key] = value
        return 1

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self)

    def hgetall(self, name: str) -> Dict[str, str]:
        return dict(self.store.get(name, {}))

    def hget(self, name: str, key: str) -> Optional[str]:
        return self.store.get(name, {}).get(key)

    def hexists(self, name: str, key: str) -> bool:
        return key in self.store.get(name, {})

    def hdel(self, name: str, *keys: str) -> int:
        values = self.store.get(name, {})
        return sum(1 for key in keys if values.pop(key, None) is not None)

    def hvals(self, name: str) -> List[str]:
        return list(self.store.get(name, {}).values())


@pytest.fixture
def redis_mock() -> FakeRedis:
    """
    In-memory Redis instance for tests.

    :returns: FakeRedis
    """
    return FakeRedis()


@pytest.fixture
def tovala_poll_results() -> Dict[str, str]:
    """
    Example result of a collective Tovala sighting between all bots.

    Built from `CHATANGO_BOTS`, so the expected result follows the configured bot list rather than
    a copy of it that drifts (it went stale when `broiestbro` stopped counting as a bot).

    :returns: Dict[str, str]
    """
    return {username.lower(): str(1) for username in CHATANGO_BOTS}
