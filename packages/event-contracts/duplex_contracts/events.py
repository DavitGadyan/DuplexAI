"""Event catalogue: every event type, its typed payload, and whether it is durable (spec §7.2, §7.3).

``EVENT_SPECS`` is the single source of truth. JSON Schema and the TypeScript
client types are generated from it (``scripts/export_schemas.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from .session import AudioFormat

# --------------------------------------------------------------------------- payloads


class Empty(BaseModel):
    pass


class SessionCreated(BaseModel):
    mode: str
    effective_mode: str
    channel: str
    fallback_reason: str | None = None


class SessionConnected(BaseModel):
    participant_id: str
    role: str = "user"
    resumed: bool = False
    replayed_from: int | None = None


class SessionEnded(BaseModel):
    reason: str


class TransportError(BaseModel):
    code: str
    message: str
    retryable: bool = False


class AudioInputStarted(BaseModel):
    format: AudioFormat


class AudioInputEnded(BaseModel):
    frames: int = 0
    duration_ms: int = 0


class AudioOutputStarted(BaseModel):
    response_id: str
    generation_id: int
    format: AudioFormat


class AudioOutputEnded(BaseModel):
    response_id: str
    generation_id: int
    duration_ms: int


class AudioOutputCancelled(BaseModel):
    response_id: str
    generation_id: int
    reason: Literal["barge_in", "superseded", "session_ended", "error"]


class SpeechStarted(BaseModel):
    during_agent_speech: bool = False


class SpeechStopped(BaseModel):
    duration_ms: int


class Transcript(BaseModel):
    text: str
    language: str = "en"
    is_final: bool
    # Session-level label only. Never a claim about who the speaker is (spec §11).
    speaker_label: str | None = None
    stt_latency_ms: int | None = None


class SpeakerDetected(BaseModel):
    speaker_label: str


class TurnStarted(BaseModel):
    role: Literal["user", "assistant"]


class TurnMetrics(BaseModel):
    endpoint_ms: int | None = None
    stt_final_ms: int | None = None
    llm_first_token_ms: int | None = None
    tts_first_audio_ms: int | None = None
    time_to_first_audio_ms: int | None = None
    total_ms: int | None = None


class TurnCompleted(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    status: Literal["completed", "interrupted"] = "completed"
    metrics: TurnMetrics = Field(default_factory=TurnMetrics)


class AgentResponseStarted(BaseModel):
    response_id: str
    generation_id: int
    reason: Literal["user_turn", "task_result", "task_update", "system"] = "user_turn"


class AgentResponseDelta(BaseModel):
    response_id: str
    generation_id: int
    text: str


class AgentResponseCompleted(BaseModel):
    response_id: str
    generation_id: int
    text: str
    route: str | None = None
    status: Literal["completed", "interrupted", "failed"] = "completed"
    metrics: TurnMetrics = Field(default_factory=TurnMetrics)


class AgentInterrupted(BaseModel):
    response_id: str
    generation_id: int
    spoken_text: str
    played_ms: int
    reason: Literal["barge_in", "superseded"] = "barge_in"


class AgentState(BaseModel):
    state: Literal["idle", "listening", "thinking", "speaking"]


class AgentDelegate(BaseModel):
    task_id: str
    task_version: int
    kind: str = "research"
    query: str
    constraints: list[str] = Field(default_factory=list)
    deadline_ms: int
    supersedes_version: int | None = None


class TaskLifecycle(BaseModel):
    task_id: str
    task_version: int
    status: str
    kind: str = "research"
    title: str | None = None


class TaskProgress(TaskLifecycle):
    step: str
    message: str
    percent: int | None = Field(default=None, ge=0, le=100)


class TaskCompleted(TaskLifecycle):
    result: dict[str, Any]
    duration_ms: int | None = None


class TaskFailed(TaskLifecycle):
    error: dict[str, Any]


class TaskCancelled(TaskLifecycle):
    reason: str = "user_requested"


class TaskSuperseded(BaseModel):
    """A result arrived for a version that is no longer current. It is recorded, never spoken."""

    task_id: str
    stale_version: int
    current_version: int
    discarded_event_type: str


class ToolEvent(BaseModel):
    tool_execution_id: str
    tool_name: str
    task_id: str | None = None
    requires_approval: bool = False
    arguments_summary: dict[str, Any] = Field(default_factory=dict)
    result_summary: str | None = None
    error: dict[str, Any] | None = None
    duration_ms: int | None = None


class ActionBody(BaseModel):
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentAction(BaseModel):
    action_id: str
    action: ActionBody
    kind: Literal["presentation", "side_effect"] = "presentation"
    requires_confirmation: bool = False
    idempotency_key: str
    origin: Literal["voice_agent", "reasoning_agent", "system"] = "voice_agent"
    tool_execution_id: str | None = None


class AgentActionRejected(BaseModel):
    action_name: str
    reason: Literal["unregistered", "schema_invalid", "not_permitted", "disabled"]
    detail: str = ""
    origin: str = "voice_agent"


class AppEvent(BaseModel):
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AppActionCompleted(BaseModel):
    action_id: str
    result: dict[str, Any] = Field(default_factory=dict)


class AppActionFailed(BaseModel):
    action_id: str
    error: str


class ListenerInsightPayload(BaseModel):
    summary: str
    topics: list[str] = Field(default_factory=list)
    action_items: list[dict[str, Any]] = Field(default_factory=list)
    coaching: list[str] = Field(default_factory=list)
    final: bool = False


class ErrorPayload(BaseModel):
    code: str
    message: str
    retryable: bool = False
    component: str | None = None


# --------------------------------------------------------------------------- catalogue


@dataclass(frozen=True)
class EventSpec:
    type: str
    payload: type[BaseModel]
    # Durable events are persisted and replayable. Ephemeral ones (partials,
    # deltas, state pings) are delivered live only. Audio never appears here:
    # it travels as binary frames and is never placed on the durable bus.
    durable: bool = True
    category: str = ""


def _specs(category: str, durable: bool, **items: type[BaseModel]) -> list[EventSpec]:
    return [EventSpec(t.replace("__", "."), p, durable, category) for t, p in items.items()]


_ALL: list[EventSpec] = [
    *_specs(
        "transport",
        True,
        session__created=SessionCreated,
        session__connected=SessionConnected,
        session__reconnected=SessionConnected,
        session__ended=SessionEnded,
        transport__error=TransportError,
    ),
    *_specs(
        "audio",
        True,
        audio__input__started=AudioInputStarted,
        audio__input__ended=AudioInputEnded,
        audio__output__started=AudioOutputStarted,
        audio__output__ended=AudioOutputEnded,
        audio__output__cancelled=AudioOutputCancelled,
    ),
    *_specs(
        "speech",
        True,
        speech__started=SpeechStarted,
        speech__stopped=SpeechStopped,
        transcript__final=Transcript,
        speaker__detected=SpeakerDetected,
    ),
    *_specs("speech", False, transcript__partial=Transcript),
    *_specs(
        "conversation",
        True,
        turn__started=TurnStarted,
        turn__completed=TurnCompleted,
        agent__response__started=AgentResponseStarted,
        agent__response__completed=AgentResponseCompleted,
        agent__interrupted=AgentInterrupted,
    ),
    *_specs("conversation", False, agent__response__delta=AgentResponseDelta, agent__state=AgentState),
    *_specs(
        "task",
        True,
        agent__delegate=AgentDelegate,
        task__queued=TaskLifecycle,
        task__started=TaskLifecycle,
        task__progress=TaskProgress,
        task__waiting_for_tool=TaskLifecycle,
        task__cancellation_requested=TaskLifecycle,
        task__completed=TaskCompleted,
        task__failed=TaskFailed,
        task__cancelled=TaskCancelled,
        task__superseded=TaskSuperseded,
    ),
    *_specs(
        "tool",
        True,
        tool__requested=ToolEvent,
        tool__approved=ToolEvent,
        tool__denied=ToolEvent,
        tool__started=ToolEvent,
        tool__completed=ToolEvent,
        tool__failed=ToolEvent,
    ),
    *_specs(
        "application",
        True,
        agent__action=AgentAction,
        agent__action__rejected=AgentActionRejected,
        app__event=AppEvent,
        app__action__completed=AppActionCompleted,
        app__action__failed=AppActionFailed,
    ),
    *_specs("listener", True, listener__insight=ListenerInsightPayload),
    *_specs("error", True, error=ErrorPayload),
]

EVENT_SPECS: dict[str, EventSpec] = {s.type: s for s in _ALL}

# Binary-frame event names from spec §7.2, reserved so nobody reuses them as JSON events.
BINARY_FRAME_EVENTS = frozenset({"audio.input.chunk", "audio.output.chunk"})


class UnknownEventType(KeyError):
    pass


def validate_payload(event_type: str, payload: dict[str, Any] | BaseModel) -> dict[str, Any]:
    """Validate a payload against its registered model and return plain JSON data."""
    spec = EVENT_SPECS.get(event_type)
    if spec is None:
        raise UnknownEventType(event_type)
    model = payload if isinstance(payload, spec.payload) else spec.payload.model_validate(
        payload.model_dump() if isinstance(payload, BaseModel) else payload
    )
    return model.model_dump(mode="json")


def is_durable(event_type: str) -> bool:
    spec = EVENT_SPECS.get(event_type)
    if spec is None:
        raise UnknownEventType(event_type)
    return spec.durable
