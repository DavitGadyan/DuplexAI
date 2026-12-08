"""Time-ordered, immutable identifiers (ULID, Crockford base32) with a type prefix.

IDs sort lexicographically by creation time, which keeps primary-key indexes
append-friendly and makes logs readable. The prefix states what the ID refers
to (``session_``, ``task_``, ``evt_`` ...), as used throughout spec.md.
"""

from __future__ import annotations

import os
import threading
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_lock = threading.Lock()
_last_ms = 0
_last_rand = 0


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(out))


def ulid() -> str:
    """Return a 26-char monotonic ULID."""
    global _last_ms, _last_rand
    with _lock:
        now = int(time.time() * 1000)
        if now <= _last_ms:
            # Same millisecond (or clock went backwards): bump the random part
            # so IDs generated in one process stay strictly increasing.
            _last_rand += 1
            now = _last_ms
        else:
            _last_ms = now
            _last_rand = int.from_bytes(os.urandom(10), "big")
        return _encode(now, 10) + _encode(_last_rand & ((1 << 80) - 1), 16)


def new_id(prefix: str) -> str:
    return f"{prefix}_{ulid()}"


def org_id() -> str:
    return new_id("org")


def project_id() -> str:
    return new_id("proj")


def agent_id() -> str:
    return new_id("agent")


def session_id() -> str:
    return new_id("session")


def conversation_id() -> str:
    return new_id("conv")


def turn_id() -> str:
    return new_id("turn")


def task_id() -> str:
    return new_id("task")


def event_id() -> str:
    return new_id("evt")


def response_id() -> str:
    return new_id("resp")


def action_id() -> str:
    return new_id("act")


def tool_execution_id() -> str:
    return new_id("texec")


def correlation_id() -> str:
    return new_id("corr")
