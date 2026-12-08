"""Ephemeral coordination store (spec §6.2): cancel flags, approvals, idempotency
markers, rate limits and the voice-priority signal.

Redis in deployment, an in-memory dict in unit tests. Nothing here is a source
of truth for completed work: that lives in PostgreSQL.
"""

from __future__ import annotations

import time
from typing import Protocol


class KV(Protocol):
    async def set(self, key: str, value: str, ttl_s: int | None = None, nx: bool = False) -> bool: ...
    async def get(self, key: str) -> str | None: ...
    async def delete(self, key: str) -> None: ...
    async def incr(self, key: str, ttl_s: int | None = None) -> int: ...
    async def decr(self, key: str) -> int: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...


class RedisKV:
    def __init__(self, url: str):
        import redis.asyncio as redis

        self._r = redis.from_url(url, decode_responses=True, socket_connect_timeout=3, socket_timeout=3)

    async def set(self, key: str, value: str, ttl_s: int | None = None, nx: bool = False) -> bool:
        return bool(await self._r.set(key, value, ex=ttl_s, nx=nx))

    async def get(self, key: str) -> str | None:
        return await self._r.get(key)

    async def delete(self, key: str) -> None:
        await self._r.delete(key)

    async def incr(self, key: str, ttl_s: int | None = None) -> int:
        value = int(await self._r.incr(key))
        if ttl_s and value == 1:
            await self._r.expire(key, ttl_s)
        return value

    async def decr(self, key: str) -> int:
        return int(await self._r.decr(key))

    async def ping(self) -> bool:
        try:
            return bool(await self._r.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self._r.aclose()


class InMemoryKV:
    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}

    def _live(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires is not None and expires < time.monotonic():
            del self._data[key]
            return None
        return value

    async def set(self, key: str, value: str, ttl_s: int | None = None, nx: bool = False) -> bool:
        if nx and self._live(key) is not None:
            return False
        self._data[key] = (value, time.monotonic() + ttl_s if ttl_s else None)
        return True

    async def get(self, key: str) -> str | None:
        return self._live(key)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def incr(self, key: str, ttl_s: int | None = None) -> int:
        current = int(self._live(key) or 0) + 1
        expires = self._data[key][1] if key in self._data else (time.monotonic() + ttl_s if ttl_s else None)
        self._data[key] = (str(current), expires)
        return current

    async def decr(self, key: str) -> int:
        current = int(self._live(key) or 0) - 1
        expires = self._data[key][1] if key in self._data else None
        self._data[key] = (str(current), expires)
        return current

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


# --------------------------------------------------------------------------- key helpers


def cancel_key(task_id: str, version: int | None = None) -> str:
    return f"duplex:task:cancel:{task_id}:{'all' if version is None else version}"


def approval_key(tool_execution_id: str) -> str:
    return f"duplex:tool:approval:{tool_execution_id}"


def idempotency_key(key: str) -> str:
    return f"duplex:task:idem:{key}"


VOICE_ACTIVE_KEY = "duplex:voice:active"


async def is_task_cancelled(kv: KV, task_id: str, version: int) -> bool:
    return bool(await kv.get(cancel_key(task_id)) or await kv.get(cancel_key(task_id, version)))


async def rate_limit_ok(kv: KV, scope: str, limit: int, window_s: int = 60) -> bool:
    """Fixed-window counter. Good enough to stop a runaway client; not a billing meter."""
    bucket = int(time.time() // window_s)
    count = await kv.incr(f"duplex:rl:{scope}:{bucket}", ttl_s=window_s * 2)
    return count <= limit
