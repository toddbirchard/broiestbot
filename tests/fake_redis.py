"""In-memory stand-in for `redis.asyncio.Redis` (with `decode_responses=True`), for unit tests.

Install it with the root conftest's `fake_async_redis` fixture, which every `get_async_redis()`
caller then receives. Nothing expires on its own: TTLs are recorded for tests to assert on.
"""

import fnmatch
from typing import Any, Dict, List, Optional, Tuple, Union


class FakeAsyncPipeline:
    """Queues commands and runs them in order on `execute`, as a non-transactional pipeline would."""

    def __init__(self, redis: "FakeAsyncRedis"):
        self._redis = redis
        self._calls: List[Tuple[str, tuple, dict]] = []

    async def __aenter__(self) -> "FakeAsyncPipeline":
        return self

    async def __aexit__(self, *args) -> None:
        self._calls.clear()

    def __getattr__(self, name: str):
        def queue(*args, **kwargs) -> "FakeAsyncPipeline":
            self._calls.append((name, args, kwargs))
            return self

        return queue

    async def execute(self) -> List[Any]:
        if self._redis.fail:
            raise self._redis.fail
        results = [await getattr(self._redis, name)(*args, **kwargs) for name, args, kwargs in self._calls]
        self._calls = []
        return results


class FakeAsyncRedis:
    """Strings, hashes & sorted sets, enough for the bot's async Redis features."""

    def __init__(self):
        self.strings: Dict[str, str] = {}
        self.hashes: Dict[str, Dict[str, str]] = {}
        self.zsets: Dict[str, Dict[str, float]] = {}
        # Last TTL set per key: seconds for `expire`/`set(ex=)`, a timestamp for `expireat`.
        self.ttls: Dict[str, int] = {}
        # Set to an exception to make every call raise it.
        self.fail: Optional[BaseException] = None
        self.calls: List[str] = []

    def _check(self, name: str) -> None:
        self.calls.append(name)
        if self.fail:
            raise self.fail

    def _exists(self, key: str) -> bool:
        return key in self.strings or key in self.hashes or key in self.zsets

    def pipeline(self, transaction: bool = True) -> FakeAsyncPipeline:
        return FakeAsyncPipeline(self)

    async def aclose(self) -> None:
        self.calls.append("aclose")

    # Strings & keys -----------------------------------------------------------------------

    async def get(self, key: str) -> Optional[str]:
        self._check("get")
        return self.strings.get(key)

    async def set(self, key: str, value: Any, ex: Optional[int] = None, nx: bool = False) -> Optional[bool]:
        self._check("set")
        if nx and key in self.strings:
            return None
        self.strings[key] = str(value)
        if ex is not None:
            self.ttls[key] = int(ex)
        return True

    async def ttl(self, key: str) -> int:
        self._check("ttl")
        if not self._exists(key):
            return -2
        return self.ttls.get(key, -1)

    async def expire(self, key: str, seconds: int) -> bool:
        self._check("expire")
        if self._exists(key):
            self.ttls[key] = int(seconds)
        return self._exists(key)

    async def expireat(self, key: str, when: int) -> bool:
        self._check("expireat")
        if self._exists(key):
            self.ttls[key] = int(when)
        return self._exists(key)

    async def keys(self, pattern: str = "*") -> List[str]:
        self._check("keys")
        names = [*self.strings, *self.hashes, *self.zsets]
        return [name for name in names if fnmatch.fnmatchcase(name, pattern)]

    # Hashes -------------------------------------------------------------------------------

    async def hset(self, key: str, field: Optional[str] = None, value: Any = None, mapping=None) -> int:
        self._check("hset")
        values = self.hashes.setdefault(key, {})
        updates = dict(mapping or {})
        if field is not None:
            updates[field] = value
        added = sum(1 for name in updates if name not in values)
        values.update({name: str(item) for name, item in updates.items()})
        return added

    async def hgetall(self, key: str) -> Dict[str, str]:
        self._check("hgetall")
        return dict(self.hashes.get(key, {}))

    async def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        self._check("hincrby")
        values = self.hashes.setdefault(key, {})
        values[field] = str(int(values.get(field, "0")) + amount)
        return int(values[field])

    # Sorted sets --------------------------------------------------------------------------

    def _sorted(self, key: str) -> List[Tuple[str, float]]:
        return sorted(self.zsets.get(key, {}).items(), key=lambda item: (item[1], item[0]))

    async def zadd(self, key: str, mapping: Dict[str, float]) -> int:
        self._check("zadd")
        members = self.zsets.setdefault(key, {})
        added = sum(1 for member in mapping if member not in members)
        members.update({member: float(score) for member, score in mapping.items()})
        return added

    async def zincrby(self, key: str, amount: float, member: str) -> float:
        self._check("zincrby")
        members = self.zsets.setdefault(key, {})
        members[member] = members.get(member, 0.0) + amount
        return members[member]

    async def zrange(
        self, key: str, start: int, end: int, withscores: bool = False
    ) -> List[Union[str, Tuple[str, float]]]:
        self._check("zrange")
        items = self._sorted(key)
        end = len(items) + end if end < 0 else end
        start = max(0, len(items) + start if start < 0 else start)
        window = items[start : end + 1]
        return list(window) if withscores else [member for member, _ in window]

    async def zrangebyscore(
        self, key: str, low: Union[str, float], high: Union[str, float], withscores: bool = False
    ) -> List[Union[str, Tuple[str, float]]]:
        self._check("zrangebyscore")
        low_value = float("-inf") if low == "-inf" else float(low)
        high_value = float("inf") if high == "+inf" else float(high)
        window = [(member, score) for member, score in self._sorted(key) if low_value <= score <= high_value]
        return window if withscores else [member for member, _ in window]

    async def zrem(self, key: str, *members: str) -> int:
        self._check("zrem")
        values = self.zsets.get(key, {})
        removed = sum(1 for member in members if values.pop(member, None) is not None)
        if key in self.zsets and not values:
            del self.zsets[key]
        return removed
