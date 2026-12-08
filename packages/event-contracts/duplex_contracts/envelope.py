"""Normalized event envelope shared by every internal and client-facing event (spec §7.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


def utcnow() -> datetime:
    return datetime.now(UTC)


class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: str = SCHEMA_VERSION
    organization_id: str
    project_id: str
    session_id: str
    conversation_id: str | None = None
    turn_id: str | None = None
    task_id: str | None = None
    # Monotonic within one session stream. Ordering is per session, never global.
    sequence: int
    timestamp: datetime = Field(default_factory=utcnow)
    # Normalized origin such as ``stt.faster-whisper`` or ``voice-agent``.
    # Provider-specific payloads never leak through; only this label does.
    source: str
    trace_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        """Client-facing JSON. ``type`` duplicates ``event_type`` for SDK ergonomics (spec §13.3)."""
        data = self.model_dump(mode="json")
        data["type"] = self.event_type
        return data
