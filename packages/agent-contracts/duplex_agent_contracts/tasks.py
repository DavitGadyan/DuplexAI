"""Agent-to-agent task protocol between the Voice Agent and the Reasoning Agent (spec §4.3, §22.2).

The Voice Agent submits a :class:`TaskRequest` and gets an immediate
acknowledgement. The Reasoning Agent publishes :class:`TaskEvent` messages
(progress, tool activity, terminal result) on the event bus. Nothing in this
module carries audio.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_TOOL = "waiting_for_tool"
    CANCELLATION_REQUESTED = "cancellation_requested"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_TASK_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})

# spec §4.3 lifecycle. Additions beyond the diagram, each needed in practice:
#   queued -> failed                       deadline expired before a worker picked it up
#   waiting_for_tool -> failed             approval timed out or the tool call failed terminally
#   waiting_for_tool -> cancellation_requested   user cancels while a confirmation is pending
#   cancellation_requested -> failed       worker crashed while cancelling
TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.QUEUED: frozenset({TaskStatus.RUNNING, TaskStatus.CANCELLED, TaskStatus.FAILED}),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_FOR_TOOL,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLATION_REQUESTED,
        }
    ),
    TaskStatus.WAITING_FOR_TOOL: frozenset(
        {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLATION_REQUESTED}
    ),
    TaskStatus.CANCELLATION_REQUESTED: frozenset({TaskStatus.CANCELLED, TaskStatus.FAILED}),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}


class InvalidTaskTransition(ValueError):
    pass


def can_transition(current: TaskStatus, new: TaskStatus) -> bool:
    return new in TASK_TRANSITIONS[current]


def assert_task_transition(current: TaskStatus, new: TaskStatus) -> None:
    if not can_transition(current, new):
        raise InvalidTaskTransition(f"task cannot go from {current.value} to {new.value}")


class TaskKind(StrEnum):
    RESEARCH = "research"
    LISTENER_ANALYSIS = "listener_analysis"


class ConversationExcerpt(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class TaskInput(BaseModel):
    """Only the context this task needs. The worker never reads the session store."""

    model_config = ConfigDict(extra="forbid")

    user_request: str
    constraints: list[str] = Field(default_factory=list)
    context_snapshot: dict[str, Any] = Field(default_factory=dict)
    conversation_excerpt: list[ConversationExcerpt] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)


class AgentTarget(BaseModel):
    """Which background agent handles the task: the built-in LangGraph agent or a customer HTTP endpoint."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["builtin", "http"] = "builtin"
    endpoint: str | None = None
    profile: str = "default"


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["reasoning.task.requested"] = "reasoning.task.requested"
    task_id: str
    organization_id: str
    project_id: str
    session_id: str
    conversation_id: str
    parent_turn_id: str | None = None
    parent_task_id: str | None = None
    # Incremented each time the user refines the request. A result is only
    # spoken if its version is still the task's current version.
    task_version: int = Field(default=1, ge=1)
    correlation_id: str
    idempotency_key: str
    trace_id: str | None = None
    kind: TaskKind = TaskKind.RESEARCH
    priority: Literal["low", "normal", "high"] = "normal"
    deadline_ms: int = Field(default=90_000, ge=1_000, le=900_000)
    cancellation_policy: Literal["cooperative"] = "cooperative"
    agent: AgentTarget = Field(default_factory=AgentTarget)
    input: TaskInput
    created_at: datetime

    @staticmethod
    def make_idempotency_key(session_id: str, parent_turn_id: str | None, task_id: str, version: int) -> str:
        return f"{session_id}-{parent_turn_id or task_id}-{task_id}-v{version}"


class Citation(BaseModel):
    source_id: str
    locator: str = ""
    title: str | None = None
    quote: str | None = None


class KeyFinding(BaseModel):
    claim: str
    evidence: list[str] = Field(default_factory=list)


class SuggestedAction(BaseModel):
    """A UI action the reasoning agent proposes. The Voice Agent's action router
    validates it against the project action schema before anything reaches the client."""

    name: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ReasoningResult(BaseModel):
    answer: str
    key_findings: list[KeyFinding] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    citations: list[Citation] = Field(default_factory=list)
    suggested_follow_up: str | None = None
    data: dict[str, Any] | None = None
    suggested_actions: list[SuggestedAction] = Field(default_factory=list)


class ActionItem(BaseModel):
    text: str
    owner_label: str | None = None


class ListenerInsight(BaseModel):
    summary: str
    topics: list[str] = Field(default_factory=list)
    action_items: list[ActionItem] = Field(default_factory=list)
    coaching: list[str] = Field(default_factory=list)
    window_start_seq: int = 0
    window_end_seq: int = 0
    final: bool = False


class TaskError(BaseModel):
    code: str
    message: str
    retryable: bool = False


class TaskEventType(StrEnum):
    STARTED = "task.started"
    PROGRESS = "task.progress"
    WAITING_FOR_TOOL = "task.waiting_for_tool"
    RESUMED = "task.resumed"
    COMPLETED = "task.completed"
    FAILED = "task.failed"
    CANCELLED = "task.cancelled"
    TOOL_REQUESTED = "tool.requested"
    TOOL_APPROVED = "tool.approved"
    TOOL_DENIED = "tool.denied"
    TOOL_STARTED = "tool.started"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"


class TaskEvent(BaseModel):
    """Message published by the Reasoning Agent on ``tasks.events.<session_id>``.

    Consumers must tolerate duplicates: dedupe on ``event_id``.
    """

    event_id: str
    type: TaskEventType
    task_id: str
    task_version: int
    session_id: str
    correlation_id: str | None = None
    trace_id: str | None = None
    timestamp: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class TaskCancelRequest(BaseModel):
    task_id: str
    # ``None`` cancels every version; a number cancels only that (superseded) version.
    task_version: int | None = None
    reason: str = "user_requested"


class ToolApprovalDecision(BaseModel):
    tool_execution_id: str
    task_id: str
    approved: bool
    decided_by: str = "user"


class TaskView(BaseModel):
    task_id: str
    session_id: str
    conversation_id: str | None
    parent_turn_id: str | None
    parent_task_id: str | None
    kind: str
    version: int
    status: TaskStatus
    priority: str
    input: dict[str, Any]
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    progress: dict[str, Any] | None
    idempotency_key: str
    correlation_id: str | None
    deadline_at: datetime | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
