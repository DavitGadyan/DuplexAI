"""Task coordinator: the Voice Agent's side of the agent-to-agent protocol (spec §4.3, §22.2).

It is the single owner of task state for a live session. It:

* submits work to the Reasoning Agent and returns immediately (the foreground
  never waits on a result);
* applies the task lifecycle state machine to incoming events;
* enforces deadlines and cooperative cancellation;
* deduplicates redelivered events by ``event_id``;
* rejects results from a superseded version so a stale answer is never spoken.

Versions: refining a running request ("focus on enterprise revenue") bumps
``task_version`` on the same ``task_id``, cancels the old run cooperatively and
submits a new one. Only an event carrying the current version can change state.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from duplex_agent_contracts import (
    TERMINAL_TASK_STATUSES,
    AgentTarget,
    ConversationExcerpt,
    ListenerInsight,
    ReasoningResult,
    TaskCancelRequest,
    TaskError,
    TaskEvent,
    TaskEventType,
    TaskInput,
    TaskKind,
    TaskRequest,
    TaskStatus,
    ToolApprovalDecision,
    can_transition,
)
from duplex_contracts.envelope import utcnow
from duplex_contracts.events import (
    AgentDelegate,
    TaskCancelled,
    TaskCompleted,
    TaskFailed,
    TaskLifecycle,
    TaskProgress,
    TaskSuperseded,
    ToolEvent,
)
from duplex_core import ids
from duplex_core.bus import BusUnavailable, Subscription, TaskBus
from duplex_core.config import TaskTuning
from duplex_core.kv import KV, approval_key, cancel_key
from duplex_core.logging import get_logger
from duplex_core.telemetry import STALE_RESULTS, TASK_ACK, TASK_DURATION, TASKS
from duplex_sessions.events import SessionEventLog, SessionIdentity
from duplex_sessions.store import SessionStore
from pydantic import ValidationError

log = get_logger("coordinator")

_STALE_RESULT_EVENTS = {TaskEventType.COMPLETED, TaskEventType.FAILED}
_TOOL_EVENTS = {
    TaskEventType.TOOL_REQUESTED: "tool.requested",
    TaskEventType.TOOL_APPROVED: "tool.approved",
    TaskEventType.TOOL_DENIED: "tool.denied",
    TaskEventType.TOOL_STARTED: "tool.started",
    TaskEventType.TOOL_COMPLETED: "tool.completed",
    TaskEventType.TOOL_FAILED: "tool.failed",
}


class TaskLimitReached(Exception):
    pass


class TaskNotActive(Exception):
    pass


@dataclass
class TrackedTask:
    task_id: str
    kind: TaskKind
    title: str
    query: str
    constraints: list[str]
    parent_turn_id: str | None
    parent_task_id: str | None
    deadline_ms: int
    correlation_id: str
    trace_id: str | None = None
    # W3C traceparent sent to the Reasoning Agent so one trace spans both agents.
    traceparent: str | None = None
    version: int = 1
    status: TaskStatus = TaskStatus.QUEUED
    started_monotonic: float = field(default_factory=time.monotonic)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    stale_reported: set[int] = field(default_factory=set)
    watchers: list[asyncio.Task] = field(default_factory=list)

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_TASK_STATUSES

    def summary(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "version": self.version,
            "status": self.status.value,
            "query": self.query,
            "constraints": list(self.constraints),
        }


CompletedCallback = Callable[[TrackedTask, dict[str, Any]], Awaitable[None]]
FailedCallback = Callable[[TrackedTask, TaskError], Awaitable[None]]
ToolApprovalCallback = Callable[[TrackedTask, ToolEvent], Awaitable[None]]
TaskEndedCallback = Callable[[TrackedTask], Awaitable[None]]


class TaskCoordinator:
    def __init__(
        self,
        *,
        identity: SessionIdentity,
        events: SessionEventLog,
        store: SessionStore,
        bus: TaskBus,
        kv: KV,
        tuning: TaskTuning,
        allowed_tools: list[str],
        agent_target: AgentTarget | None = None,
        context_provider: Callable[[], dict[str, Any]] | None = None,
        excerpt_provider: Callable[[], list[ConversationExcerpt]] | None = None,
        on_completed: CompletedCallback | None = None,
        on_failed: FailedCallback | None = None,
        on_tool_approval: ToolApprovalCallback | None = None,
        on_ended: TaskEndedCallback | None = None,
    ):
        self.identity = identity
        self._events = events
        self._store = store
        self._bus = bus
        self._kv = kv
        self._tuning = tuning
        self._allowed_tools = list(allowed_tools)
        self._agent_target = agent_target or AgentTarget()
        self._context = context_provider or (lambda: {})
        self._excerpt = excerpt_provider or (lambda: [])
        self._on_completed = on_completed
        self._on_failed = on_failed
        self._on_tool_approval = on_tool_approval
        self._on_ended = on_ended
        self.tasks: OrderedDict[str, TrackedTask] = OrderedDict()
        self._seen_events: OrderedDict[str, None] = OrderedDict()
        self._subscription: Subscription | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self._subscription = await self._bus.subscribe_task_events(self.identity.session_id, self.on_task_event)

    async def close(self, reason: str = "session_ended") -> None:
        await self.cancel_all(reason, wait=False)
        if self._subscription:
            await self._subscription.stop()
            self._subscription = None
        for task in self.tasks.values():
            self._stop_watchers(task)

    def active(self, kind: TaskKind | None = TaskKind.RESEARCH) -> list[TrackedTask]:
        return [t for t in self.tasks.values() if not t.terminal and (kind is None or t.kind == kind)]

    def latest_active(self) -> TrackedTask | None:
        active = self.active()
        return active[-1] if active else None

    # ------------------------------------------------------------------ submit / refine / cancel

    async def delegate(
        self,
        query: str,
        *,
        constraints: list[str] | None = None,
        parent_turn_id: str | None = None,
        parent_task_id: str | None = None,
        kind: TaskKind = TaskKind.RESEARCH,
        deadline_ms: int | None = None,
        context: dict[str, Any] | None = None,
        trace_id: str | None = None,
        traceparent: str | None = None,
    ) -> TrackedTask:
        if kind == TaskKind.RESEARCH and len(self.active()) >= self._tuning.max_concurrent_per_session:
            raise TaskLimitReached(f"{self._tuning.max_concurrent_per_session} tasks are already running")
        decided = time.perf_counter()
        task = TrackedTask(
            task_id=ids.task_id(),
            kind=kind,
            title=_title(query),
            query=query.strip(),
            constraints=list(constraints or []),
            parent_turn_id=parent_turn_id,
            parent_task_id=parent_task_id,
            deadline_ms=deadline_ms or self._tuning.default_deadline_ms,
            correlation_id=ids.correlation_id(),
            trace_id=trace_id,
            traceparent=traceparent,
        )
        self.tasks[task.task_id] = task
        request = self._build_request(task, context)
        await self._store.create_task(
            {
                "id": task.task_id,
                "conversation_id": self.identity.conversation_id,
                "parent_turn_id": parent_turn_id,
                "parent_task_id": parent_task_id,
                "kind": kind.value,
                "title": task.title,
                "version": 1,
                "status": TaskStatus.QUEUED.value,
                "priority": request.priority,
                "input": request.input.model_dump(mode="json"),
                "idempotency_key": request.idempotency_key,
                "correlation_id": task.correlation_id,
                "trace_id": trace_id,
                "deadline_at": utcnow() + timedelta(milliseconds=task.deadline_ms),
            }
        )
        await self._submit(task, request, supersedes=None, decided=decided)
        return task

    async def refine(self, task_id: str, constraint: str, *, parent_turn_id: str | None = None) -> TrackedTask:
        """Apply a follow-up constraint: supersede the running version with a new one."""
        async with self._lock:
            task = self.tasks.get(task_id)
            if task is None or task.terminal:
                raise TaskNotActive(task_id)
            old = task.version
            # Flag the old run first so a worker that has not started it yet skips it.
            await self._kv.set(cancel_key(task.task_id, old), "superseded", ttl_s=3600)
            with contextlib.suppress(BusUnavailable):
                await self._bus.publish_cancel(TaskCancelRequest(task_id=task.task_id, task_version=old, reason="superseded"))
            self._stop_watchers(task)
            task.version = old + 1
            task.constraints.append(constraint.strip())
            task.status = TaskStatus.QUEUED  # a new version is a new run
            task.parent_turn_id = parent_turn_id or task.parent_turn_id
            task.started_monotonic = time.monotonic()
            request = self._build_request(task, None)
            await self._store.update_task(
                task.task_id,
                version=task.version,
                status=TaskStatus.QUEUED.value,
                input=request.input.model_dump(mode="json"),
                progress=None,
                started_at=None,
                deadline_at=utcnow() + timedelta(milliseconds=task.deadline_ms),
            )
        await self._submit(task, request, supersedes=old, decided=time.perf_counter())
        return task

    async def _submit(self, task: TrackedTask, request: TaskRequest, *, supersedes: int | None, decided: float) -> None:
        await self._events.emit(
            "agent.delegate",
            AgentDelegate(
                task_id=task.task_id,
                task_version=task.version,
                kind=task.kind.value,
                query=task.query,
                constraints=task.constraints,
                deadline_ms=task.deadline_ms,
                supersedes_version=supersedes,
            ),
            turn_id=task.parent_turn_id,
            task_id=task.task_id,
            trace_id=task.trace_id,
        )
        await self._events.emit("task.queued", self._lifecycle(task), task_id=task.task_id, trace_id=task.trace_id)
        try:
            await self._bus.publish_task(request)
        except BusUnavailable as exc:
            # Never lose a durable task silently: fail it visibly.
            await self._fail(task, TaskError(code="bus_unavailable", message=str(exc), retryable=True), notify=False)
            raise
        TASK_ACK.observe(time.perf_counter() - decided)
        version = task.version
        task.watchers.append(asyncio.create_task(self._deadline_watch(task, version)))

    async def cancel(self, task_id: str, reason: str = "user_requested") -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.terminal or task.status == TaskStatus.CANCELLATION_REQUESTED:
            return False
        await self._kv.set(cancel_key(task.task_id), reason, ttl_s=3600)
        with contextlib.suppress(BusUnavailable):
            await self._bus.publish_cancel(TaskCancelRequest(task_id=task.task_id, reason=reason))
        if task.status == TaskStatus.QUEUED:
            await self._finish_cancelled(task, reason)
            return True
        task.status = TaskStatus.CANCELLATION_REQUESTED
        await self._store.update_task(task.task_id, status=task.status.value)
        await self._events.emit("task.cancellation_requested", self._lifecycle(task), task_id=task.task_id)
        version = task.version
        task.watchers.append(asyncio.create_task(self._cancel_grace(task, version, reason)))
        return True

    async def cancel_all(self, reason: str, *, wait: bool = True) -> int:
        count = 0
        for task in list(self.tasks.values()):
            if task.terminal:
                continue
            if wait:
                count += int(await self.cancel(task.task_id, reason))
            else:
                # Session is ending: flag workers and close out locally without a grace period.
                with contextlib.suppress(Exception):
                    await self._kv.set(cancel_key(task.task_id), reason, ttl_s=3600)
                    await self._bus.publish_cancel(TaskCancelRequest(task_id=task.task_id, reason=reason))
                await self._finish_cancelled(task, reason)
                count += 1
        return count

    async def decide_tool(self, tool_execution_id: str, task_id: str, approved: bool, decided_by: str = "user") -> None:
        await self._kv.set(approval_key(tool_execution_id), "approved" if approved else "denied", ttl_s=600)
        with contextlib.suppress(BusUnavailable):
            await self._bus.publish_approval(
                ToolApprovalDecision(tool_execution_id=tool_execution_id, task_id=task_id, approved=approved, decided_by=decided_by)
            )

    # ------------------------------------------------------------------ events from the Reasoning Agent

    async def on_task_event(self, event: TaskEvent) -> None:
        if event.event_id in self._seen_events:
            return  # at-least-once delivery: duplicates are expected and ignored
        self._seen_events[event.event_id] = None
        while len(self._seen_events) > 4096:
            self._seen_events.popitem(last=False)

        task = self.tasks.get(event.task_id)
        if task is None:
            return
        async with self._lock:
            await self._apply(task, event)

    async def _apply(self, task: TrackedTask, event: TaskEvent) -> None:
        kind = event.type
        if event.task_version != task.version:
            # A superseded run confirming its own cancellation is expected and silent.
            # A superseded run delivering a *result* is the dangerous case: record it, never speak it.
            if kind in _STALE_RESULT_EVENTS and event.task_version not in task.stale_reported:
                task.stale_reported.add(event.task_version)
                STALE_RESULTS.inc()
                await self._events.emit(
                    "task.superseded",
                    TaskSuperseded(
                        task_id=task.task_id,
                        stale_version=event.task_version,
                        current_version=task.version,
                        discarded_event_type=kind.value,
                    ),
                    task_id=task.task_id,
                    source="voice-agent",
                )
            return
        if task.terminal:
            return

        # Events can arrive without an explicit "started" (redelivery, ordering): imply it.
        if task.status == TaskStatus.QUEUED and kind != TaskEventType.CANCELLED:
            task.status = TaskStatus.RUNNING
            await self._store.update_task(task.task_id, status=task.status.value, started_at=utcnow(), attempts=int(event.payload.get("attempt", 1)))
            await self._events.emit("task.started", self._lifecycle(task), task_id=task.task_id, source="reasoning-agent", trace_id=task.trace_id)
            if kind == TaskEventType.STARTED:
                return
        elif kind == TaskEventType.STARTED:
            return

        if kind == TaskEventType.PROGRESS:
            payload = TaskProgress(
                **self._lifecycle(task).model_dump(),
                step=str(event.payload.get("step", "working"))[:80],
                message=str(event.payload.get("message", ""))[:300],
                percent=event.payload.get("percent"),
            )
            await self._store.update_task(task.task_id, progress={"step": payload.step, "message": payload.message, "percent": payload.percent})
            await self._events.emit("task.progress", payload, task_id=task.task_id, source="reasoning-agent", trace_id=task.trace_id)
        elif kind == TaskEventType.WAITING_FOR_TOOL:
            if can_transition(task.status, TaskStatus.WAITING_FOR_TOOL):
                task.status = TaskStatus.WAITING_FOR_TOOL
                await self._store.update_task(task.task_id, status=task.status.value)
                await self._events.emit("task.waiting_for_tool", self._lifecycle(task), task_id=task.task_id, source="reasoning-agent")
        elif kind == TaskEventType.RESUMED:
            if task.status == TaskStatus.WAITING_FOR_TOOL:
                task.status = TaskStatus.RUNNING
                await self._store.update_task(task.task_id, status=task.status.value)
                await self._events.emit(
                    "task.progress",
                    TaskProgress(**self._lifecycle(task).model_dump(), step="resumed", message="Continuing after tool call"),
                    task_id=task.task_id, source="reasoning-agent",
                )
        elif kind in _TOOL_EVENTS:
            try:
                tool = ToolEvent.model_validate({**event.payload, "task_id": task.task_id})
            except ValidationError:
                log.warning("tool_event_invalid", task_id=task.task_id, type=kind.value)
                return
            await self._events.emit(_TOOL_EVENTS[kind], tool, task_id=task.task_id, source="tool-gateway", trace_id=task.trace_id)
            if kind == TaskEventType.TOOL_REQUESTED and tool.requires_approval and self._on_tool_approval:
                await self._on_tool_approval(task, tool)
        elif kind == TaskEventType.COMPLETED:
            if task.status == TaskStatus.CANCELLATION_REQUESTED:
                # The user cancelled while the worker was finishing. The result is discarded.
                await self._finish_cancelled(task, "user_requested")
                return
            await self._complete(task, event.payload.get("result") or {})
        elif kind == TaskEventType.FAILED:
            try:
                error = TaskError.model_validate(event.payload.get("error") or {})
            except ValidationError:
                error = TaskError(code="unknown", message="task failed")
            if task.status == TaskStatus.CANCELLATION_REQUESTED:
                await self._finish_cancelled(task, "user_requested")
            else:
                await self._fail(task, error)
        elif kind == TaskEventType.CANCELLED:
            await self._finish_cancelled(task, str(event.payload.get("reason", "user_requested")))

    # ------------------------------------------------------------------ terminal transitions

    async def _complete(self, task: TrackedTask, raw: dict[str, Any]) -> None:
        model = ListenerInsight if task.kind == TaskKind.LISTENER_ANALYSIS else ReasoningResult
        try:
            result = model.model_validate(raw).model_dump(mode="json")
        except ValidationError as exc:
            await self._fail(task, TaskError(code="invalid_result", message=f"result failed schema validation: {exc.error_count()} error(s)"))
            return
        task.status = TaskStatus.COMPLETED
        task.result = result
        self._stop_watchers(task)
        duration = time.monotonic() - task.started_monotonic
        TASKS.labels(status="completed", kind=task.kind.value).inc()
        TASK_DURATION.labels(kind=task.kind.value).observe(duration)
        await self._store.update_task(task.task_id, status=task.status.value, result=result, completed_at=utcnow())
        await self._events.emit(
            "task.completed",
            TaskCompleted(**self._lifecycle(task).model_dump(), result=result, duration_ms=int(duration * 1000)),
            task_id=task.task_id, source="reasoning-agent", trace_id=task.trace_id,
        )
        if self._on_completed:
            await self._on_completed(task, result)
        if self._on_ended:
            await self._on_ended(task)

    async def _fail(self, task: TrackedTask, error: TaskError, *, notify: bool = True) -> None:
        if task.terminal:
            return
        task.status = TaskStatus.FAILED
        task.error = error.model_dump()
        self._stop_watchers(task)
        TASKS.labels(status="failed", kind=task.kind.value).inc()
        await self._store.update_task(task.task_id, status=task.status.value, error=task.error, completed_at=utcnow())
        await self._events.emit(
            "task.failed", TaskFailed(**self._lifecycle(task).model_dump(), error=task.error),
            task_id=task.task_id, source="reasoning-agent", trace_id=task.trace_id,
        )
        if notify and self._on_failed:
            await self._on_failed(task, error)
        if self._on_ended:
            await self._on_ended(task)

    async def _finish_cancelled(self, task: TrackedTask, reason: str) -> None:
        if task.terminal:
            return
        task.status = TaskStatus.CANCELLED
        self._stop_watchers(task)
        TASKS.labels(status="cancelled", kind=task.kind.value).inc()
        await self._store.update_task(task.task_id, status=task.status.value, completed_at=utcnow())
        await self._events.emit(
            "task.cancelled", TaskCancelled(**self._lifecycle(task).model_dump(), reason=reason[:80]), task_id=task.task_id
        )
        if self._on_ended:
            await self._on_ended(task)

    # ------------------------------------------------------------------ timers

    async def _deadline_watch(self, task: TrackedTask, version: int) -> None:
        await asyncio.sleep(task.deadline_ms / 1000 + 1.5)
        if task.version != version or task.terminal:
            return
        log.warning("task_deadline_exceeded", task_id=task.task_id, deadline_ms=task.deadline_ms)
        with contextlib.suppress(Exception):
            await self._kv.set(cancel_key(task.task_id, version), "deadline_exceeded", ttl_s=3600)
            await self._bus.publish_cancel(TaskCancelRequest(task_id=task.task_id, task_version=version, reason="deadline_exceeded"))
        async with self._lock:
            # Our own watcher is in task.watchers; _fail cancels it, which is fine: we are done.
            await asyncio.shield(
                self._fail(task, TaskError(code="deadline_exceeded", message="the task did not finish before its deadline", retryable=True))
            )

    async def _cancel_grace(self, task: TrackedTask, version: int, reason: str) -> None:
        await asyncio.sleep(self._tuning.cancel_grace_ms / 1000)
        if task.version != version or task.terminal:
            return
        async with self._lock:
            await asyncio.shield(self._finish_cancelled(task, reason))

    def _stop_watchers(self, task: TrackedTask) -> None:
        current = asyncio.current_task()
        for watcher in task.watchers:
            if watcher is not current and not watcher.done():
                watcher.cancel()
        task.watchers = [w for w in task.watchers if w is current]

    # ------------------------------------------------------------------ helpers

    def _lifecycle(self, task: TrackedTask) -> TaskLifecycle:
        return TaskLifecycle(
            task_id=task.task_id, task_version=task.version, status=task.status.value, kind=task.kind.value, title=task.title
        )

    def _build_request(self, task: TrackedTask, context: dict[str, Any] | None) -> TaskRequest:
        return TaskRequest(
            task_id=task.task_id,
            organization_id=self.identity.organization_id,
            project_id=self.identity.project_id,
            session_id=self.identity.session_id,
            conversation_id=self.identity.conversation_id,
            parent_turn_id=task.parent_turn_id,
            parent_task_id=task.parent_task_id,
            task_version=task.version,
            correlation_id=task.correlation_id,
            idempotency_key=TaskRequest.make_idempotency_key(
                self.identity.session_id, task.parent_turn_id, task.task_id, task.version
            ),
            trace_id=task.traceparent,
            kind=task.kind,
            deadline_ms=task.deadline_ms,
            agent=self._agent_target,
            input=TaskInput(
                user_request=task.query,
                constraints=task.constraints,
                # Only what this task needs: a bounded snapshot, never the session store.
                context_snapshot=context if context is not None else self._context(),
                conversation_excerpt=self._excerpt() if task.kind == TaskKind.RESEARCH else [],
                allowed_tools=self._allowed_tools if task.kind == TaskKind.RESEARCH else [],
            ),
            created_at=utcnow(),
        )


def _title(query: str) -> str:
    text = " ".join(query.split())
    return text if len(text) <= 90 else text[:87].rstrip() + "..."
