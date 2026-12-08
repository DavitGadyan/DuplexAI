"""Tenant-scoped data access.

Every read or write of a tenant-owned table goes through this module, and every
function takes ``org_id``. ``scoped()`` is the only place a tenant query is
built, so the organisation filter cannot be forgotten at a call site
(spec §14: enforce tenant isolation at the query layer).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from duplex_core import ids

from . import models as m

T = TypeVar("T")


class NotFound(Exception):
    def __init__(self, kind: str, ident: str):
        super().__init__(f"{kind} '{ident}' not found")
        self.kind = kind
        self.ident = ident


def scoped(model: type[T], org_id: str) -> Select[tuple[T]]:
    return select(model).where(model.organization_id == org_id)  # type: ignore[attr-defined]


async def _one(db: AsyncSession, stmt: Select, kind: str, ident: str):
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        # Same error whether the row is missing or belongs to another tenant:
        # existence is never leaked across organisations.
        raise NotFound(kind, ident)
    return row


# --------------------------------------------------------------------------- auth / tenancy


async def api_key_by_prefix(db: AsyncSession, prefix: str) -> m.ApiKey | None:
    """Pre-authentication lookup: the only query that is not tenant-scoped by design."""
    return (
        await db.execute(select(m.ApiKey).where(m.ApiKey.key_prefix == prefix, m.ApiKey.revoked_at.is_(None)))
    ).scalar_one_or_none()


async def touch_api_key(db: AsyncSession, key_id: str) -> None:
    await db.execute(update(m.ApiKey).where(m.ApiKey.id == key_id).values(last_used_at=func.now()))


async def get_project(db: AsyncSession, org_id: str, project_id: str) -> m.Project:
    return await _one(db, scoped(m.Project, org_id).where(m.Project.id == project_id), "project", project_id)


async def list_projects(db: AsyncSession, org_id: str) -> Sequence[m.Project]:
    return (await db.execute(scoped(m.Project, org_id).order_by(m.Project.created_at))).scalars().all()


# --------------------------------------------------------------------------- agents


async def create_agent(db: AsyncSession, org_id: str, project_id: str, name: str, config: dict[str, Any]) -> m.Agent:
    await get_project(db, org_id, project_id)
    agent = m.Agent(id=ids.agent_id(), organization_id=org_id, project_id=project_id, name=name, current_version=1)
    db.add(agent)
    await db.flush()
    db.add(m.AgentVersion(id=ids.new_id("agentv"), organization_id=org_id, agent_id=agent.id, version=1, config=config))
    await db.flush()
    return agent


async def get_agent(db: AsyncSession, org_id: str, agent_id: str) -> m.Agent:
    return await _one(db, scoped(m.Agent, org_id).where(m.Agent.id == agent_id), "agent", agent_id)


async def list_agents(db: AsyncSession, org_id: str, project_id: str | None = None) -> Sequence[m.Agent]:
    stmt = scoped(m.Agent, org_id).order_by(m.Agent.created_at)
    if project_id:
        stmt = stmt.where(m.Agent.project_id == project_id)
    return (await db.execute(stmt)).scalars().all()


async def get_agent_config(db: AsyncSession, org_id: str, agent_id: str, version: int | None = None) -> tuple[m.Agent, dict[str, Any]]:
    agent = await get_agent(db, org_id, agent_id)
    v = version or agent.current_version
    row = await _one(
        db,
        scoped(m.AgentVersion, org_id).where(m.AgentVersion.agent_id == agent_id, m.AgentVersion.version == v),
        "agent_version",
        f"{agent_id}@{v}",
    )
    return agent, row.config


async def update_agent(db: AsyncSession, org_id: str, agent_id: str, name: str | None, config: dict[str, Any] | None) -> m.Agent:
    agent = await get_agent(db, org_id, agent_id)
    if name:
        agent.name = name
    if config is not None:
        # Configuration is versioned, never edited in place, so old sessions stay reproducible.
        agent.current_version += 1
        db.add(
            m.AgentVersion(
                id=ids.new_id("agentv"), organization_id=org_id, agent_id=agent.id, version=agent.current_version, config=config
            )
        )
    await db.flush()
    return agent


# --------------------------------------------------------------------------- sessions


async def create_session(db: AsyncSession, **fields: Any) -> m.Session:
    row = m.Session(**fields)
    db.add(row)
    # Flush parents before children: these models declare foreign keys but no ORM
    # relationships, so the unit of work does not order the inserts for us.
    await db.flush()
    db.add(
        m.Conversation(
            id=fields["conversation_id"],
            organization_id=fields["organization_id"],
            project_id=fields["project_id"],
            session_id=fields["id"],
        )
    )
    await db.flush()
    return row


async def get_session(db: AsyncSession, org_id: str, session_id: str) -> m.Session:
    return await _one(db, scoped(m.Session, org_id).where(m.Session.id == session_id), "session", session_id)


async def list_sessions(
    db: AsyncSession, org_id: str, project_id: str | None = None, limit: int = 50, status: str | None = None
) -> Sequence[m.Session]:
    stmt = scoped(m.Session, org_id).order_by(m.Session.created_at.desc()).limit(min(limit, 200))
    if project_id:
        stmt = stmt.where(m.Session.project_id == project_id)
    if status:
        stmt = stmt.where(m.Session.status == status)
    return (await db.execute(stmt)).scalars().all()


async def update_session(db: AsyncSession, org_id: str, session_id: str, **fields: Any) -> None:
    await db.execute(
        update(m.Session).where(m.Session.organization_id == org_id, m.Session.id == session_id).values(**fields)
    )


async def count_live_sessions(db: AsyncSession, org_id: str | None = None) -> int:
    stmt = select(func.count()).select_from(m.Session).where(m.Session.status.in_(("connecting", "active", "reconnecting")))
    if org_id:
        stmt = stmt.where(m.Session.organization_id == org_id)
    return int((await db.execute(stmt)).scalar_one())


async def add_participant(db: AsyncSession, org_id: str, session_id: str, role: str, identity: str | None, app_role: str) -> m.SessionParticipant:
    row = m.SessionParticipant(
        id=ids.new_id("part"), organization_id=org_id, session_id=session_id, role=role, identity=identity, app_role=app_role
    )
    db.add(row)
    await db.flush()
    return row


async def list_participants(db: AsyncSession, org_id: str, session_id: str) -> Sequence[m.SessionParticipant]:
    return (
        await db.execute(scoped(m.SessionParticipant, org_id).where(m.SessionParticipant.session_id == session_id))
    ).scalars().all()


async def delete_session(db: AsyncSession, org_id: str, session_id: str) -> None:
    """Deletion workflow: removes the session and, by cascade, its events, turns, tasks and participants."""
    await get_session(db, org_id, session_id)
    for model in (m.ToolExecution, m.UsageRecord):
        await db.execute(delete(model).where(model.organization_id == org_id, model.session_id == session_id))
    await db.execute(delete(m.Session).where(m.Session.organization_id == org_id, m.Session.id == session_id))


# --------------------------------------------------------------------------- events / turns


async def insert_events(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    # Idempotent: a retried write of the same event is ignored.
    await db.execute(pg_insert(m.Event).values(rows).on_conflict_do_nothing())


async def list_events(
    db: AsyncSession,
    org_id: str,
    session_id: str,
    after_sequence: int = 0,
    limit: int = 500,
    event_types: list[str] | None = None,
) -> Sequence[m.Event]:
    stmt = (
        scoped(m.Event, org_id)
        .where(m.Event.session_id == session_id, m.Event.sequence > after_sequence)
        .order_by(m.Event.sequence)
        .limit(min(limit, 2000))
    )
    if event_types:
        stmt = stmt.where(m.Event.event_type.in_(event_types))
    return (await db.execute(stmt)).scalars().all()


async def max_sequence(db: AsyncSession, org_id: str, session_id: str) -> int:
    return int(
        (
            await db.execute(
                select(func.coalesce(func.max(m.Event.sequence), 0)).where(
                    m.Event.organization_id == org_id, m.Event.session_id == session_id
                )
            )
        ).scalar_one()
    )


async def upsert_turn(db: AsyncSession, row: dict[str, Any]) -> None:
    stmt = pg_insert(m.Turn).values(row)
    updatable = {k: stmt.excluded[k] for k in ("text", "status", "metrics", "completed_at", "response_id") if k in row}
    await db.execute(stmt.on_conflict_do_update(index_elements=[m.Turn.id], set_=updatable) if updatable else stmt.on_conflict_do_nothing())


async def list_turns(db: AsyncSession, org_id: str, session_id: str) -> Sequence[m.Turn]:
    return (
        await db.execute(scoped(m.Turn, org_id).where(m.Turn.session_id == session_id).order_by(m.Turn.started_at, m.Turn.id))
    ).scalars().all()


# --------------------------------------------------------------------------- tasks


async def create_task(db: AsyncSession, **fields: Any) -> None:
    await db.execute(pg_insert(m.BackgroundTask).values(**fields).on_conflict_do_nothing(index_elements=[m.BackgroundTask.id]))


async def update_task(db: AsyncSession, org_id: str, task_id: str, **fields: Any) -> None:
    await db.execute(
        update(m.BackgroundTask)
        .where(m.BackgroundTask.organization_id == org_id, m.BackgroundTask.id == task_id)
        .values(**fields)
    )


async def get_task(db: AsyncSession, org_id: str, task_id: str) -> m.BackgroundTask:
    return await _one(db, scoped(m.BackgroundTask, org_id).where(m.BackgroundTask.id == task_id), "task", task_id)


async def list_tasks(
    db: AsyncSession, org_id: str, session_id: str | None = None, project_id: str | None = None, limit: int = 100
) -> Sequence[m.BackgroundTask]:
    stmt = scoped(m.BackgroundTask, org_id).order_by(m.BackgroundTask.created_at.desc()).limit(min(limit, 500))
    if session_id:
        stmt = stmt.where(m.BackgroundTask.session_id == session_id)
    if project_id:
        stmt = stmt.where(m.BackgroundTask.project_id == project_id)
    return (await db.execute(stmt)).scalars().all()


async def overdue_tasks(db: AsyncSession, now: datetime) -> Sequence[m.BackgroundTask]:
    """Cross-tenant maintenance query used only by the event worker's reaper."""
    return (
        await db.execute(
            select(m.BackgroundTask).where(
                m.BackgroundTask.status.in_(("queued", "running", "waiting_for_tool", "cancellation_requested")),
                m.BackgroundTask.deadline_at.is_not(None),
                m.BackgroundTask.deadline_at < now,
            )
        )
    ).scalars().all()


# --------------------------------------------------------------------------- tools / actions / audit / usage


async def list_tools(db: AsyncSession, org_id: str, project_id: str, enabled_only: bool = False) -> Sequence[m.ToolDefinition]:
    stmt = scoped(m.ToolDefinition, org_id).where(m.ToolDefinition.project_id == project_id).order_by(m.ToolDefinition.name)
    if enabled_only:
        stmt = stmt.where(m.ToolDefinition.enabled.is_(True))
    return (await db.execute(stmt)).scalars().all()


async def upsert_tool(db: AsyncSession, org_id: str, project_id: str, name: str, **fields: Any) -> m.ToolDefinition:
    await get_project(db, org_id, project_id)
    existing = (
        await db.execute(scoped(m.ToolDefinition, org_id).where(m.ToolDefinition.project_id == project_id, m.ToolDefinition.name == name))
    ).scalar_one_or_none()
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        await db.flush()
        return existing
    row = m.ToolDefinition(id=ids.new_id("tool"), organization_id=org_id, project_id=project_id, name=name, **fields)
    db.add(row)
    await db.flush()
    return row


async def list_mcp_servers(db: AsyncSession, org_id: str, project_id: str) -> Sequence[m.McpServer]:
    return (
        await db.execute(scoped(m.McpServer, org_id).where(m.McpServer.project_id == project_id).order_by(m.McpServer.name))
    ).scalars().all()


async def list_actions(db: AsyncSession, org_id: str, project_id: str) -> Sequence[m.ActionDefinition]:
    return (
        await db.execute(
            scoped(m.ActionDefinition, org_id).where(m.ActionDefinition.project_id == project_id).order_by(m.ActionDefinition.name)
        )
    ).scalars().all()


async def insert_tool_execution(db: AsyncSession, **fields: Any) -> None:
    db.add(m.ToolExecution(**fields))
    await db.flush()


async def update_tool_execution(db: AsyncSession, org_id: str, exec_id: str, **fields: Any) -> None:
    await db.execute(
        update(m.ToolExecution).where(m.ToolExecution.organization_id == org_id, m.ToolExecution.id == exec_id).values(**fields)
    )


async def tool_execution_by_idempotency(db: AsyncSession, org_id: str, key: str) -> m.ToolExecution | None:
    return (
        await db.execute(scoped(m.ToolExecution, org_id).where(m.ToolExecution.idempotency_key == key))
    ).scalar_one_or_none()


async def list_tool_executions(
    db: AsyncSession, org_id: str, project_id: str | None = None, session_id: str | None = None, limit: int = 100
) -> Sequence[m.ToolExecution]:
    stmt = scoped(m.ToolExecution, org_id).order_by(m.ToolExecution.created_at.desc()).limit(min(limit, 500))
    if project_id:
        stmt = stmt.where(m.ToolExecution.project_id == project_id)
    if session_id:
        stmt = stmt.where(m.ToolExecution.session_id == session_id)
    return (await db.execute(stmt)).scalars().all()


async def audit(
    db: AsyncSession, org_id: str, actor: str, action: str, target: str = "", outcome: str = "ok",
    detail: dict[str, Any] | None = None, project_id: str | None = None,
) -> None:
    db.add(
        m.AuditLog(
            id=ids.new_id("audit"), organization_id=org_id, project_id=project_id, actor=actor,
            action=action, target=target, outcome=outcome, detail=detail or {},
        )
    )


async def list_audit(db: AsyncSession, org_id: str, project_id: str | None = None, limit: int = 100) -> Sequence[m.AuditLog]:
    stmt = scoped(m.AuditLog, org_id).order_by(m.AuditLog.created_at.desc()).limit(min(limit, 500))
    if project_id:
        stmt = stmt.where(m.AuditLog.project_id == project_id)
    return (await db.execute(stmt)).scalars().all()


async def record_usage(
    db: AsyncSession, org_id: str, project_id: str, session_id: str | None, kind: str, quantity: float, unit: str,
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        m.UsageRecord(
            id=ids.new_id("usage"), organization_id=org_id, project_id=project_id, session_id=session_id,
            kind=kind, quantity=quantity, unit=unit, detail=detail or {},
        )
    )


# --------------------------------------------------------------------------- evaluations


async def create_evaluation(db: AsyncSession, org_id: str, project_id: str, kind: str, config: dict[str, Any], session_id: str | None = None) -> m.Evaluation:
    await get_project(db, org_id, project_id)
    row = m.Evaluation(id=ids.new_id("eval"), organization_id=org_id, project_id=project_id, kind=kind, config=config, session_id=session_id, status="queued")
    db.add(row)
    await db.flush()
    return row


async def get_evaluation(db: AsyncSession, org_id: str, evaluation_id: str) -> m.Evaluation:
    return await _one(db, scoped(m.Evaluation, org_id).where(m.Evaluation.id == evaluation_id), "evaluation", evaluation_id)


async def list_evaluations(db: AsyncSession, org_id: str, project_id: str | None = None, limit: int = 50) -> Sequence[m.Evaluation]:
    stmt = scoped(m.Evaluation, org_id).order_by(m.Evaluation.created_at.desc()).limit(min(limit, 200))
    if project_id:
        stmt = stmt.where(m.Evaluation.project_id == project_id)
    return (await db.execute(stmt)).scalars().all()


async def list_evaluation_results(db: AsyncSession, org_id: str, evaluation_id: str) -> Sequence[m.EvaluationResult]:
    return (
        await db.execute(
            scoped(m.EvaluationResult, org_id).where(m.EvaluationResult.evaluation_id == evaluation_id).order_by(m.EvaluationResult.created_at)
        )
    ).scalars().all()
