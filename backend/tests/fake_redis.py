"""Tiny in-memory stand-in for the Redis commands the shared store uses.

CI has no Redis server, so the RedisStore branch is exercised against this instead of being left
untested. It implements exactly the surface RedisStore touches.
"""

import fnmatch


class _Pipeline:
    def __init__(self, server: "FakeRedis") -> None:
        self.server = server
        self.ops: list[tuple[str, tuple]] = []

    def incr(self, key: str) -> "_Pipeline":
        self.ops.append(("incr", (key,)))
        return self

    def expire(self, key: str, seconds: int) -> "_Pipeline":
        self.ops.append(("expire", (key, seconds)))
        return self

    def execute(self) -> list[int]:
        results = []
        for name, args in self.ops:
            results.append(getattr(self.server, name)(*args))
        self.ops.clear()
        return results


class FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttl: dict[str, int] = {}

    def pipeline(self) -> _Pipeline:
        return _Pipeline(self)

    def incr(self, key: str) -> int:
        value = int(self.strings.get(key, 0)) + 1
        self.strings[key] = str(value)
        return value

    def expire(self, key: str, seconds: int) -> bool:
        self.ttl[key] = int(seconds)
        return True

    def get(self, key: str) -> str | None:
        return self.strings.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.strings[key] = value
        if ex:
            self.ttl[key] = int(ex)
        return True

    def hincrby(self, key: str, field: str, amount: int) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = str(int(bucket.get(field, 0)) + amount)
        return int(bucket[field])

    def hset(self, key: str, field: str, value: object) -> int:
        self.hashes.setdefault(key, {})[field] = str(value)
        return 1

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def delete(self, key: str) -> int:
        removed = 0
        for store in (self.strings, self.hashes, self.ttl):
            removed += 1 if store.pop(key, None) is not None else 0
        return removed

    def scan_iter(self, match: str, count: int = 100) -> list[str]:
        keys = set(self.strings) | set(self.hashes)
        return [key for key in keys if fnmatch.fnmatch(key, match)]
