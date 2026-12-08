"""Persistence port used by a live session.

The voice runtime talks to :class:`SessionStore`, never to SQL directly. The
PostgreSQL implementation is the durable source of truth (spec §6.2); the
in-memory one backs unit tests.

Writes are scoped to the session's own organisation at construction time, so a
live session cannot touch another tenant's rows even by mistake.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from duplex_contracts.envelope import EventEnvelope, utcnow
from duplex_core.db import Database, repo


class SessionStore(Protocol):
    async def append_events(self, events: list[EventEnvelope]) -> None: ...
    async def list_events(self, after_sequence: int, limit: int = 2000) -> list[EventEnvelope]: ...
    async def save_turn(self, turn: dict[str, Any]) -> None: ...
    async def create_task(self, task: dict[str, Any]) -> None: ...
    async def update_task(self, task_id: str, **fields: Any) -> None: ...
    async def update_session(self, **fields: Any) -> None: ...
    async def audit(self, actor: str, action: str, target: str = "", outcome: str = "ok", detail: dict[str, Any] | None = None) -> None: ...
    async def record_usage(self, kind: str, quantity: float, unit: str, detail: dict[str, Any] | None = None) -> None: ...


class InMemorySessionStore:
    def __init__(self) -> None:
        self.events: list[EventEnvelope] = []
        self.turns: dict[str, dict[str, Any]] = {}
        self.tasks: dict[str, dict[str, Any]] = {}
        self.session: dict[str, Any] = {}
        self.audit_log: list[dict[str, Any]] = []
        self.usage: list[dict[str, Any]] = []

    async def append_events(self, events: list[EventEnvelope]) -> None:
        seen = {e.event_id for e in self.events}
        self.events.extend(e for e in events if e.event_id not in seen)

    async def list_events(self, after_sequence: int, limit: int = 2000) -> list[EventEnvelope]:
        return sorted((e for e in self.events if e.sequence > after_sequence), key=lambda e: e.sequence)[:limit]

    async def save_turn(self, turn: dict[str, Any]) -> None:
        self.turns[turn["id"]] = {**self.turns.get(turn["id"], {}), **turn}

    async def create_task(self, task: dict[str, Any]) -> None:
        self.tasks.setdefault(task["id"], dict(task))

    async def update_task(self, task_id: str, **fields: Any) -> None:
        self.tasks.setdefault(task_id, {"id": task_id}).update(fields)

    async def update_session(self, **fields: Any) -> None:
        self.session.update(fields)

    async def audit(self, actor: str, action: str, target: str = "", outcome: str = "ok", detail: dict[str, Any] | None = None) -> None:
        self.audit_log.append({"actor": actor, "action": action, "target": target, "outcome": outcome, "detail": detail or {}})

    async def record_usage(self, kind: str, quantity: float, unit: str, detail: dict[str, Any] | None = None) -> None:
        self.usage.append({"kind": kind, "quantity": quantity, "unit": unit, "detail": detail or {}})


def envelope_to_row(e: EventEnvelope) -> dict[str, Any]:
    return {
        "event_id": e.event_id,
        "organization_id": e.organization_id,
        "project_id": e.project_id,
        "session_id": e.session_id,
        "conversation_id": e.conversation_id,
        "turn_id": e.turn_id,
        "task_id": e.task_id,
        "sequence": e.sequence,
        "event_type": e.event_type,
        "schema_version": e.schema_version,
        "source": e.source,
        "trace_id": e.trace_id,
        "timestamp": e.timestamp,
        "payload": e.payload,
    }


def row_to_envelope(row) -> EventEnvelope:
    return EventEnvelope(
        event_id=row.event_id,
        event_type=row.event_type,
        schema_version=row.schema_version,
        organization_id=row.organization_id,
        project_id=row.project_id,
        session_id=row.session_id,
        conversation_id=row.conversation_id,
        turn_id=row.turn_id,
        task_id=row.task_id,
        sequence=row.sequence,
        timestamp=row.timestamp,
        source=row.source,
        trace_id=row.trace_id,
        payload=row.payload,
    )


class PgSessionStore:
    def __init__(self, db: Database, *, organization_id: str, project_id: str, session_id: str):
        self._db = db
        self._org = organization_id
        self._project = project_id
        self._session = session_id

    async def append_events(self, events: list[EventEnvelope]) -> None:
        if not events:
            return
        async with self._db.session() as s:
            await repo.insert_events(s, [envelope_to_row(e) for e in events])
            await repo.update_session(s, self._org, self._session, last_sequence=max(e.sequence for e in events))

    async def list_events(self, after_sequence: int, limit: int = 2000) -> list[EventEnvelope]:
        async with self._db.session() as s:
            rows = await repo.list_events(s, self._org, self._session, after_sequence, limit)
            return [row_to_envelope(r) for r in rows]

    async def save_turn(self, turn: dict[str, Any]) -> None:
        async with self._db.session() as s:
            await repo.upsert_turn(s, {"organization_id": self._org, "session_id": self._session, **turn})

    async def create_task(self, task: dict[str, Any]) -> None:
        async with self._db.session() as s:
            await repo.create_task(
                s, organization_id=self._org, project_id=self._project, session_id=self._session, **task
            )

    async def update_task(self, task_id: str, **fields: Any) -> None:
        async with self._db.session() as s:
            await repo.update_task(s, self._org, task_id, **fields)

    async def update_session(self, **fields: Any) -> None:
        async with self._db.session() as s:
            await repo.update_session(s, self._org, self._session, **fields)

    async def audit(self, actor: str, action: str, target: str = "", outcome: str = "ok", detail: dict[str, Any] | None = None) -> None:
        async with self._db.session() as s:
            await repo.audit(s, self._org, actor, action, target, outcome, {"session_id": self._session, **(detail or {})}, self._project)

    async def record_usage(self, kind: str, quantity: float, unit: str, detail: dict[str, Any] | None = None) -> None:
        async with self._db.session() as s:
            await repo.record_usage(s, self._org, self._project, self._session, kind, quantity, unit, detail)


def now() -> datetime:
    return utcnow()
