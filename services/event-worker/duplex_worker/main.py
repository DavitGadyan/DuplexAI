"""Event worker: maintenance jobs that must run even when no session is live.

    python -m duplex_worker.main

* **Task reaper**: a task past its deadline that is still non-terminal means its
  owning session process died. It is failed with ``deadline_exceeded`` so
  nothing stays "running" forever (spec §16.2 worker crash).
* **Retention**: sessions older than the project's retention window are deleted
  with their events, turns and tasks (spec §15.3).
* **Post-session evaluation**: every completed session gets a summary of
  objective metrics computed from its own event log (spec §17.3 layer 3).
"""

from __future__ import annotations

import asyncio
import signal
from datetime import timedelta
from typing import Any

from duplex_contracts.envelope import utcnow
from duplex_core import ids
from duplex_core.config import PlatformConfig, get_platform_config, get_settings
from duplex_core.db import Database, get_database, repo
from duplex_core.db import models as m
from duplex_core.logging import configure_logging, get_logger
from prometheus_client import Counter, start_http_server
from sqlalchemy import delete, select

log = get_logger("event-worker")

REAPED = Counter("duplex_tasks_reaped_total", "Orphaned tasks failed by the reaper")
RETAINED_DELETED = Counter("duplex_retention_deleted_sessions_total", "Sessions removed by retention")
POST_EVALS = Counter("duplex_post_session_evaluations_total", "Post-session evaluations written")

REAP_GRACE_S = 30


async def reap_overdue_tasks(db: Database) -> int:
    cutoff = utcnow() - timedelta(seconds=REAP_GRACE_S)
    async with db.session() as s:
        rows = await repo.overdue_tasks(s, cutoff)
        for task in rows:
            await repo.update_task(
                s, task.organization_id, task.id, status="failed", completed_at=utcnow(),
                error={"code": "deadline_exceeded", "message": "task was still open after its deadline and was closed by the reaper", "retryable": True},
            )
            await repo.audit(s, task.organization_id, "event-worker", "task.reaped", task.id, "deadline_exceeded",
                             {"session_id": task.session_id, "previous_status": task.status}, task.project_id)
    if rows:
        REAPED.inc(len(rows))
        log.warning("tasks_reaped", count=len(rows))
    return len(rows)


async def apply_retention(db: Database, config: PlatformConfig) -> int:
    """Delete ended sessions older than their project's retention window."""
    deleted = 0
    now = utcnow()
    async with db.session() as s:
        projects = (await s.execute(select(m.Project))).scalars().all()
    for project in projects:
        days = project.retention_days or config.retention.default_days
        cutoff = now - timedelta(days=days)
        async with db.session() as s:
            rows = (
                await s.execute(
                    select(m.Session.id).where(
                        m.Session.organization_id == project.organization_id, m.Session.project_id == project.id,
                        m.Session.ended_at.is_not(None), m.Session.ended_at < cutoff,
                    ).limit(500)
                )
            ).scalars().all()
            for session_id in rows:
                await repo.delete_session(s, project.organization_id, session_id)
            if rows:
                await repo.audit(s, project.organization_id, "event-worker", "retention.sessions_deleted", project.id, "ok",
                                 {"count": len(rows), "retention_days": days}, project.id)
            await s.execute(
                delete(m.AuditLog).where(m.AuditLog.organization_id == project.organization_id, m.AuditLog.project_id == project.id,
                                         m.AuditLog.created_at < now - timedelta(days=max(days, 90)))
            )
        deleted += len(rows)
    if deleted:
        RETAINED_DELETED.inc(deleted)
        log.info("retention_applied", sessions_deleted=deleted)
    return deleted


def _pct(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def summarize_session(events: list[Any], turns: list[Any], tasks: list[Any]) -> dict[str, Any]:
    """Objective post-session metrics. No model judgement involved."""
    by_type: dict[str, int] = {}
    for e in events:
        by_type[e.event_type] = by_type.get(e.event_type, 0) + 1
    assistant = [t for t in turns if t.role == "assistant"]
    ttfa = [t.metrics["time_to_first_audio_ms"] for t in assistant if t.metrics.get("time_to_first_audio_ms") is not None]
    first_token = [t.metrics["llm_first_token_ms"] for t in assistant if t.metrics.get("llm_first_token_ms") is not None]
    task_status: dict[str, int] = {}
    for t in tasks:
        task_status[t.status] = task_status.get(t.status, 0) + 1
    finished = sum(task_status.get(s, 0) for s in ("completed", "failed", "cancelled"))
    return {
        "user_turns": sum(1 for t in turns if t.role == "user"),
        "assistant_turns": len(assistant),
        "interrupted_turns": sum(1 for t in assistant if t.status == "interrupted"),
        "time_to_first_audio_ms": {"p50": _pct(ttfa, 50), "p95": _pct(ttfa, 95), "n": len(ttfa)},
        "llm_first_token_ms": {"p50": _pct(first_token, 50), "p95": _pct(first_token, 95), "n": len(first_token)},
        "tasks": task_status,
        "task_completion_rate": round(task_status.get("completed", 0) / finished, 3) if finished else None,
        "stale_results_discarded": by_type.get("task.superseded", 0),
        "tool_calls": {"completed": by_type.get("tool.completed", 0), "failed": by_type.get("tool.failed", 0), "denied": by_type.get("tool.denied", 0)},
        "actions": {"sent": by_type.get("agent.action", 0), "rejected": by_type.get("agent.action.rejected", 0),
                    "completed": by_type.get("app.action.completed", 0), "failed": by_type.get("app.action.failed", 0)},
        "errors": by_type.get("error", 0) + by_type.get("transport.error", 0),
        "reconnects": by_type.get("session.reconnected", 0),
        "events": len(events),
    }


async def evaluate_finished_sessions(db: Database, limit: int = 20) -> int:
    async with db.session() as s:
        done = (
            select(m.Evaluation.session_id).where(m.Evaluation.kind == "post_session", m.Evaluation.session_id.is_not(None))
        )
        sessions = (
            await s.execute(
                select(m.Session).where(m.Session.status == "completed", m.Session.id.not_in(done)).order_by(m.Session.ended_at.desc()).limit(limit)
            )
        ).scalars().all()
    written = 0
    for session in sessions:
        async with db.session() as s:
            events = await repo.list_events(s, session.organization_id, session.id, 0, 2000)
            turns = await repo.list_turns(s, session.organization_id, session.id)
            tasks = await repo.list_tasks(s, session.organization_id, session_id=session.id)
            summary = summarize_session(list(events), list(turns), list(tasks))
            summary["mode"] = session.effective_mode
            summary["end_reason"] = session.end_reason
            s.add(
                m.Evaluation(
                    id=ids.new_id("eval"), organization_id=session.organization_id, project_id=session.project_id, kind="post_session",
                    status="completed", config={"session_id": session.id}, summary=summary, session_id=session.id, completed_at=utcnow(),
                )
            )
        written += 1
    if written:
        POST_EVALS.inc(written)
    return written


async def run(stop: asyncio.Event) -> None:
    config = get_platform_config()
    db = get_database()
    last_retention = 0.0
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        try:
            await reap_overdue_tasks(db)
            await evaluate_finished_sessions(db)
            if loop.time() - last_retention >= config.retention.sweep_interval_s:
                last_retention = loop.time()
                await apply_retention(db, config)
        except Exception:  # noqa: BLE001 - keep the loop alive; the next pass retries
            log.exception("maintenance_pass_failed")
        try:
            await asyncio.wait_for(stop.wait(), 15)
        except TimeoutError:
            pass
    await db.dispose()


async def main() -> None:
    settings = get_settings()
    configure_logging("event-worker", settings.duplex_log_level, settings.duplex_log_transcripts)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    start_http_server(9102)
    log.info("event_worker_started")
    await run(stop)


if __name__ == "__main__":
    asyncio.run(main())
