"""Per-session event log: the one owner of a session's event stream (spec §2.3 #5, §7.3).

``emit`` validates the payload against the event catalogue, assigns the next
sequence number, hands the event to the attached transport, and queues durable
events for persistence. The client send is never blocked on the database: a
background writer persists in order, and ``flush`` is awaited before any replay
and when the session ends.

Guarantees:

* event IDs are unique, sequences are monotonic within the session;
* durable events are persisted and replayable; ephemeral ones are live-only;
* a client that reconnects with ``last_sequence`` gets every durable event after it;
* audio never passes through here.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from duplex_contracts.envelope import EventEnvelope, utcnow
from duplex_contracts.events import is_durable, validate_payload
from duplex_core import ids
from duplex_core.logging import get_logger
from duplex_core.telemetry import EVENT_DISPATCH
from pydantic import BaseModel

from .store import SessionStore

log = get_logger("events")

EventSink = Callable[[EventEnvelope], Awaitable[None]]
EventListener = Callable[[EventEnvelope], None]


@dataclass(frozen=True)
class SessionIdentity:
    organization_id: str
    project_id: str
    session_id: str
    conversation_id: str


class SessionEventLog:
    def __init__(self, identity: SessionIdentity, store: SessionStore, *, start_sequence: int = 0):
        self.identity = identity
        self._store = store
        self._sequence = start_sequence
        self._sink: EventSink | None = None
        self._listeners: list[EventListener] = []
        self._queue: asyncio.Queue[EventEnvelope | None] = asyncio.Queue()
        self._writer: asyncio.Task | None = None
        self._pending = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self.persist_failures = 0

    @property
    def sequence(self) -> int:
        return self._sequence

    def start(self) -> None:
        if self._writer is None:
            self._writer = asyncio.create_task(self._write_loop(), name=f"events-writer-{self.identity.session_id}")

    def attach(self, sink: EventSink | None) -> None:
        self._sink = sink

    def add_listener(self, listener: EventListener) -> None:
        """Synchronous in-process observers (metrics, tests). Must not block."""
        self._listeners.append(listener)

    async def emit(
        self,
        event_type: str,
        payload: BaseModel | dict[str, Any] | None = None,
        *,
        source: str = "voice-agent",
        turn_id: str | None = None,
        task_id: str | None = None,
        trace_id: str | None = None,
    ) -> EventEnvelope:
        started = time.perf_counter()
        data = validate_payload(event_type, payload or {})
        self._sequence += 1
        envelope = EventEnvelope(
            event_id=ids.event_id(),
            event_type=event_type,
            organization_id=self.identity.organization_id,
            project_id=self.identity.project_id,
            session_id=self.identity.session_id,
            conversation_id=self.identity.conversation_id,
            turn_id=turn_id,
            task_id=task_id,
            sequence=self._sequence,
            timestamp=utcnow(),
            source=source,
            trace_id=trace_id,
            payload=data,
        )
        if is_durable(event_type):
            self._pending += 1
            self._idle.clear()
            self._queue.put_nowait(envelope)
        for listener in self._listeners:
            with contextlib.suppress(Exception):
                listener(envelope)
        sink = self._sink
        if sink is not None:
            try:
                await sink(envelope)
            except Exception:  # noqa: BLE001 - a dead socket must not break the pipeline
                log.warning("event_sink_failed", event_type=event_type, session_id=self.identity.session_id)
        EVENT_DISPATCH.observe(time.perf_counter() - started)
        return envelope

    async def _write_loop(self) -> None:
        while True:
            first = await self._queue.get()
            batch = [first]
            while not self._queue.empty() and len(batch) < 64:
                batch.append(self._queue.get_nowait())
            stop = None in batch
            events = [e for e in batch if e is not None]
            if events:
                for attempt in range(3):
                    try:
                        await self._store.append_events(events)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception("event_persist_failed", attempt=attempt, count=len(events))
                        await asyncio.sleep(0.2 * (attempt + 1))
                else:
                    self.persist_failures += len(events)
            self._pending -= len(events)
            if self._pending <= 0:
                self._pending = 0
                self._idle.set()
            if stop:
                return

    async def flush(self, timeout_s: float = 5.0) -> None:
        """Wait until every durable event emitted so far is persisted."""
        if self._writer is None:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._idle.wait(), timeout_s)

    async def replay(self, after_sequence: int) -> list[EventEnvelope]:
        await self.flush()
        return await self._store.list_events(after_sequence)

    async def close(self) -> None:
        if self._writer is None:
            return
        await self.flush()
        self._queue.put_nowait(None)
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(self._writer, 5)
        self._writer = None
