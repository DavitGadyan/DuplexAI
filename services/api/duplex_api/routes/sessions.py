"""Session, event and task endpoints (spec §13.1)."""

from __future__ import annotations

from typing import Any

from duplex_agent_contracts import TaskStatus, TaskView
from duplex_contracts.session import (
    SessionCreateRequest,
    SessionCreateResponse,
    SessionTokenResponse,
    SessionView,
)
from duplex_core.db import repo
from duplex_sessions.service import ApiError
from duplex_sessions.store import row_to_envelope
from fastapi import APIRouter, Query, Response

from ..deps import Auth, State

router = APIRouter(prefix="/v1", tags=["sessions"])


def task_view(row) -> TaskView:
    return TaskView(
        task_id=row.id, session_id=row.session_id, conversation_id=row.conversation_id, parent_turn_id=row.parent_turn_id,
        parent_task_id=row.parent_task_id, kind=row.kind, version=row.version, status=TaskStatus(row.status), priority=row.priority,
        input=row.input, result=row.result, error=row.error, progress=row.progress, idempotency_key=row.idempotency_key,
        correlation_id=row.correlation_id, deadline_at=row.deadline_at, attempts=row.attempts, created_at=row.created_at,
        started_at=row.started_at, completed_at=row.completed_at,
    )


@router.post("/sessions", response_model=SessionCreateResponse, status_code=201)
async def create_session(body: SessionCreateRequest, state: State, principal: Auth):
    return await state.sessions.create(principal, body)


@router.get("/sessions", response_model=list[SessionView])
async def list_sessions(state: State, principal: Auth, project_id: str | None = None, status: str | None = None, limit: int = Query(50, ge=1, le=200)):
    return await state.sessions.list(principal, project_id, limit, status)


@router.get("/sessions/{session_id}", response_model=SessionView)
async def get_session(session_id: str, state: State, principal: Auth):
    return await state.sessions.get(principal, session_id)


@router.post("/sessions/{session_id}/token", response_model=SessionTokenResponse)
async def create_token(session_id: str, state: State, principal: Auth):
    return await state.sessions.issue_token(principal, session_id)


@router.post("/sessions/{session_id}/end", response_model=SessionView)
async def end_session(session_id: str, state: State, principal: Auth):
    view = await state.sessions.get(principal, session_id)  # tenant check before touching the live session
    if not await state.registry.end(view.session_id, "ended_by_api"):
        return await state.sessions.mark_ended(principal, session_id, "ended_by_api")
    return await state.sessions.get(principal, session_id)


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str, state: State, principal: Auth):
    """Deletion workflow (spec §15.3): removes the session with its events, turns and tasks."""
    view = await state.sessions.get(principal, session_id)
    await state.registry.end(view.session_id, "deleted")
    await state.sessions.delete(principal, session_id)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/events")
async def session_events(
    session_id: str, state: State, principal: Auth,
    after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=2000), types: str | None = None,
) -> dict[str, Any]:
    """Persisted event history, in sequence order. Use ``after`` to page or replay."""
    await state.sessions.get(principal, session_id)
    live = state.registry.get(session_id)
    if live is not None:
        await live.events.flush()
    async with state.db.session() as s:
        rows = await repo.list_events(s, principal.organization_id, session_id, after, limit, types.split(",") if types else None)
    events = [row_to_envelope(r).to_wire() for r in rows]
    return {"session_id": session_id, "events": events, "next_after": events[-1]["sequence"] if events else after}


@router.get("/sessions/{session_id}/turns")
async def session_turns(session_id: str, state: State, principal: Auth) -> dict[str, Any]:
    await state.sessions.get(principal, session_id)
    async with state.db.session() as s:
        rows = await repo.list_turns(s, principal.organization_id, session_id)
    return {
        "session_id": session_id,
        "turns": [
            {"turn_id": t.id, "role": t.role, "text": t.text, "status": t.status, "metrics": t.metrics,
             "started_at": t.started_at, "completed_at": t.completed_at, "trace_id": t.trace_id}
            for t in rows
        ],
    }


@router.get("/sessions/{session_id}/tasks", response_model=list[TaskView])
async def session_tasks(session_id: str, state: State, principal: Auth):
    await state.sessions.get(principal, session_id)
    async with state.db.session() as s:
        return [task_view(r) for r in await repo.list_tasks(s, principal.organization_id, session_id=session_id)]


@router.get("/tasks", response_model=list[TaskView])
async def list_tasks(state: State, principal: Auth, project_id: str | None = None, limit: int = Query(100, ge=1, le=500)):
    async with state.db.session() as s:
        return [task_view(r) for r in await repo.list_tasks(s, principal.organization_id, project_id=project_id, limit=limit)]


@router.get("/tasks/{task_id}", response_model=TaskView)
async def get_task(task_id: str, state: State, principal: Auth):
    async with state.db.session() as s:
        try:
            return task_view(await repo.get_task(s, principal.organization_id, task_id))
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc


@router.post("/tasks/{task_id}/cancel", response_model=TaskView)
async def cancel_task(task_id: str, state: State, principal: Auth):
    async with state.db.session() as s:
        try:
            row = await repo.get_task(s, principal.organization_id, task_id)
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
    live = state.registry.get(row.session_id)
    coordinator = getattr(live, "coordinator", None)
    if coordinator is None or not await coordinator.cancel(task_id, "cancelled_by_api"):
        raise ApiError(409, "task_not_active", "the task is not running", "Only queued or running tasks of a live session can be cancelled.")
    if live is not None:
        await live.events.flush()
    async with state.db.session() as s:
        return task_view(await repo.get_task(s, principal.organization_id, task_id))
