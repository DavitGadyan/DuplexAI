"""Session contract: modes, lifecycle state machine and REST shapes (spec §6.3, §13.2)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SessionMode(StrEnum):
    CASCADED = "cascaded"
    NATIVE_V2V = "native_v2v"
    HYBRID = "hybrid"
    LISTENER = "listener"


class SessionStatus(StrEnum):
    CREATED = "created"
    CONNECTING = "connecting"
    ACTIVE = "active"
    RECONNECTING = "reconnecting"
    ENDING = "ending"
    COMPLETED = "completed"
    FAILED = "failed"


# spec §6.3 state diagram. ``created -> ending`` is added so a session that was
# never joined can still be ended cleanly through the REST API.
SESSION_TRANSITIONS: dict[SessionStatus, frozenset[SessionStatus]] = {
    SessionStatus.CREATED: frozenset({SessionStatus.CONNECTING, SessionStatus.ENDING, SessionStatus.FAILED}),
    SessionStatus.CONNECTING: frozenset({SessionStatus.ACTIVE, SessionStatus.FAILED}),
    SessionStatus.ACTIVE: frozenset(
        {SessionStatus.RECONNECTING, SessionStatus.ENDING, SessionStatus.FAILED}
    ),
    SessionStatus.RECONNECTING: frozenset(
        {SessionStatus.ACTIVE, SessionStatus.ENDING, SessionStatus.FAILED}
    ),
    SessionStatus.ENDING: frozenset({SessionStatus.COMPLETED}),
    SessionStatus.COMPLETED: frozenset(),
    SessionStatus.FAILED: frozenset(),
}

TERMINAL_SESSION_STATUSES = frozenset({SessionStatus.COMPLETED, SessionStatus.FAILED})


class InvalidTransition(ValueError):
    pass


def assert_session_transition(current: SessionStatus, new: SessionStatus) -> None:
    if new not in SESSION_TRANSITIONS[current]:
        raise InvalidTransition(f"session cannot go from {current.value} to {new.value}")


class AudioFormat(BaseModel):
    """Every audio stream declares its format (spec §8.1)."""

    model_config = ConfigDict(extra="forbid")

    encoding: Literal["pcm16"] = "pcm16"
    sample_rate: Literal[16000, 24000] = 16000
    channels: Literal[1] = 1
    frame_ms: int = Field(default=20, ge=10, le=120)

    @property
    def bytes_per_ms(self) -> float:
        return self.sample_rate * 2 * self.channels / 1000


INPUT_AUDIO_FORMAT = AudioFormat(sample_rate=16000, frame_ms=20)
OUTPUT_AUDIO_FORMAT = AudioFormat(sample_rate=24000, frame_ms=40)


class VoiceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "configured_default"
    voice: str | None = None
    language: str = "en"


class RecordingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False


class ConsentState(BaseModel):
    """Recorded per session. Listener mode refuses to start audio without it."""

    model_config = ConfigDict(extra="forbid")

    listening_consent: bool = False
    recording_consent: bool = False
    granted_by: str | None = None
    granted_at: datetime | None = None


class SessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    agent_id: str
    channel: Literal["web", "mobile", "phone"] = "web"
    mode: SessionMode = SessionMode.HYBRID
    voice: VoiceSelection = Field(default_factory=VoiceSelection)
    context: dict[str, Any] = Field(default_factory=dict)
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    consent: ConsentState = Field(default_factory=ConsentState)
    participant_identity: str | None = None


class TransportInfo(BaseModel):
    type: Literal["websocket"] = "websocket"
    connection_url: str
    input_format: AudioFormat = INPUT_AUDIO_FORMAT
    output_format: AudioFormat = OUTPUT_AUDIO_FORMAT


class SessionCreateResponse(BaseModel):
    session_id: str
    conversation_id: str
    status: SessionStatus
    mode: SessionMode
    # The mode actually running. Differs from ``mode`` only when a configured
    # fallback was applied (for example native_v2v -> cascaded).
    effective_mode: SessionMode
    fallback_reason: str | None = None
    transport: TransportInfo
    client_token: str
    expires_at: datetime


class SessionTokenResponse(BaseModel):
    session_id: str
    client_token: str
    expires_at: datetime


class SessionView(BaseModel):
    session_id: str
    organization_id: str
    project_id: str
    agent_id: str
    agent_version: int
    conversation_id: str | None
    channel: str
    transport: str
    mode: SessionMode
    effective_mode: SessionMode
    status: SessionStatus
    provider_refs: dict[str, Any]
    context: dict[str, Any]
    consent: dict[str, Any]
    recording_enabled: bool
    last_sequence: int
    created_at: datetime
    activated_at: datetime | None
    ended_at: datetime | None
    end_reason: str | None
