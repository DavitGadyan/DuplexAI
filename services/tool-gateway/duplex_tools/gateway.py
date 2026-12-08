"""Central tool gateway (spec §10.3). Every tool call from any agent goes through
``ToolGateway.execute``. The model never touches a tool handler directly.

Checks, in order:

1. the tool is registered and enabled for the project;
2. it is on the per-task allowlist the Voice Agent attached to the task;
3. arguments validate against the tool's JSON Schema;
4. an identical call (same idempotency key) is not executed twice;
5. tools marked ``requires_approval`` wait for an explicit human decision;
6. execution is bounded by a timeout, a retry policy and a result size limit;
7. sensitive fields are masked in everything that is logged, audited or returned.

Failures come back as structured errors for the agent to reason about; the
gateway does not raise into the agent loop.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import jsonschema
from duplex_agent_contracts import SuggestedAction, TaskEventType
from duplex_core import ids
from duplex_core.kv import KV, approval_key, is_task_cancelled
from duplex_core.logging import get_logger
from duplex_core.telemetry import TOOL_CALLS, span

log = get_logger("tool-gateway")

SENSITIVE_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "credential", "ssn", "card_number")
MASK = "[filtered]"


def filter_sensitive(value: Any, depth: int = 0) -> Any:
    """Mask values whose key looks sensitive. Applied to arguments and results."""
    if depth > 6:
        return value
    if isinstance(value, dict):
        return {
            k: (MASK if any(p in str(k).lower() for p in SENSITIVE_KEY_PARTS) else filter_sensitive(v, depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [filter_sensitive(v, depth + 1) for v in value[:200]]
    return value


@dataclass
class ToolContext:
    organization_id: str
    project_id: str
    session_id: str | None = None
    task_id: str | None = None
    task_version: int = 1
    trace_id: str | None = None


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    summary: str = ""
    error: dict[str, Any] | None = None
    # UI actions this result makes useful. They are proposals: the action router validates them.
    ui_hints: list[SuggestedAction] = field(default_factory=list)
    tool_execution_id: str | None = None
    deduplicated: bool = False

    def for_agent(self) -> dict[str, Any]:
        return {"ok": True, "result": self.data} if self.ok else {"ok": False, "error": self.error}


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    kind: str = "internal"  # internal | mcp
    side_effect: bool = False
    requires_approval: bool = False
    timeout_ms: int = 15_000
    max_retries: int = 0
    max_result_bytes: int = 16_000
    enabled: bool = True

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema,
                "requires_approval": self.requires_approval, "side_effect": self.side_effect}


class ToolAuditStore(Protocol):
    async def insert(self, row: dict[str, Any]) -> None: ...
    async def update(self, org_id: str, exec_id: str, **fields: Any) -> None: ...
    async def find_by_idempotency(self, org_id: str, key: str) -> dict[str, Any] | None: ...
    async def audit(self, org_id: str, project_id: str, actor: str, action: str, target: str, outcome: str, detail: dict[str, Any]) -> None: ...


class InMemoryToolAuditStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.audit_log: list[dict[str, Any]] = []

    async def insert(self, row: dict[str, Any]) -> None:
        self.rows[row["id"]] = dict(row)

    async def update(self, org_id: str, exec_id: str, **fields: Any) -> None:
        if exec_id in self.rows and self.rows[exec_id]["organization_id"] == org_id:
            self.rows[exec_id].update(fields)

    async def find_by_idempotency(self, org_id: str, key: str) -> dict[str, Any] | None:
        return next((r for r in self.rows.values() if r.get("idempotency_key") == key and r["organization_id"] == org_id), None)

    async def audit(self, org_id, project_id, actor, action, target, outcome, detail) -> None:
        self.audit_log.append({"organization_id": org_id, "project_id": project_id, "actor": actor, "action": action,
                               "target": target, "outcome": outcome, "detail": detail})


class PgToolAuditStore:
    def __init__(self, db):
        self._db = db

    async def insert(self, row: dict[str, Any]) -> None:
        from duplex_core.db import repo

        async with self._db.session() as s:
            await repo.insert_tool_execution(s, **row)

    async def update(self, org_id: str, exec_id: str, **fields: Any) -> None:
        from duplex_core.db import repo

        async with self._db.session() as s:
            await repo.update_tool_execution(s, org_id, exec_id, **fields)

    async def find_by_idempotency(self, org_id: str, key: str) -> dict[str, Any] | None:
        from duplex_core.db import repo

        async with self._db.session() as s:
            row = await repo.tool_execution_by_idempotency(s, org_id, key)
            if row is None:
                return None
            return {"id": row.id, "status": row.status, "result_summary": row.result_summary, "error": row.error}

    async def audit(self, org_id, project_id, actor, action, target, outcome, detail) -> None:
        from duplex_core.db import repo

        async with self._db.session() as s:
            await repo.audit(s, org_id, actor, action, target, outcome, detail, project_id)


EmitFn = Callable[[TaskEventType, dict[str, Any]], Awaitable[None]]
# Per-project policy: tool name -> {"enabled": bool, "requires_approval": bool}. ``None`` means
# "no project policy source" (tests); a dict means only the tools listed in it may run.
PolicyFn = Callable[[ToolContext], Awaitable[dict[str, dict[str, Any]] | None]]


async def _noop_emit(_type: TaskEventType, _payload: dict[str, Any]) -> None:
    return None


class ToolGateway:
    def __init__(
        self,
        specs: dict[str, ToolSpec],
        audit: ToolAuditStore,
        kv: KV,
        *,
        approval_timeout_ms: int = 60_000,
        approval_poll_s: float = 0.2,
        policy: PolicyFn | None = None,
    ):
        self._specs = specs
        self._validators = {n: jsonschema.Draft202012Validator(s.input_schema) for n, s in specs.items()}
        self._audit = audit
        self._kv = kv
        self._approval_timeout_ms = approval_timeout_ms
        self._approval_poll_s = approval_poll_s
        self._policy = policy
        # In-process cache of completed results so an idempotent replay returns the same data.
        self._completed: dict[str, ToolResult] = {}

    def describe(self, allowed: list[str]) -> list[dict[str, Any]]:
        return [s.describe() for n, s in sorted(self._specs.items()) if s.enabled and n in allowed]

    def spec(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolContext,
        *,
        allowed: list[str],
        idempotency_key: str | None = None,
        emit: EmitFn = _noop_emit,
    ) -> ToolResult:
        spec = self._specs.get(name)
        if spec is None or not spec.enabled:
            return await self._refuse(name, arguments, ctx, "tool_not_registered", f"'{name}' is not a registered tool")
        requires_approval = spec.requires_approval
        if self._policy is not None:
            project = (await self._policy(ctx) or {}).get(name)
            if project is None or not project.get("enabled", False):
                return await self._refuse(name, arguments, ctx, "tool_not_registered", f"'{name}' is not enabled for this project")
            # A project can tighten a tool's policy, never loosen it.
            requires_approval = requires_approval or bool(project.get("requires_approval"))
        if name not in allowed:
            return await self._refuse(name, arguments, ctx, "tool_not_permitted", f"'{name}' is not allowed for this task")
        if not isinstance(arguments, dict):
            return await self._refuse(name, {}, ctx, "invalid_arguments", "arguments must be an object")
        errors = sorted(self._validators[name].iter_errors(arguments), key=lambda e: list(e.path))
        if errors:
            detail = "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:3])
            return await self._refuse(name, arguments, ctx, "invalid_arguments", detail[:400])

        key = idempotency_key or f"{ctx.task_id or ctx.session_id}:v{ctx.task_version}:{name}:{_digest(arguments)}"
        if key in self._completed:
            cached = self._completed[key]
            return ToolResult(cached.ok, cached.data, cached.summary, cached.error, cached.ui_hints, cached.tool_execution_id, deduplicated=True)
        previous = await self._audit.find_by_idempotency(ctx.organization_id, key)
        if previous is not None and previous["status"] == "completed":
            # Executed by an earlier attempt (for example before a worker crash). Never run a side effect twice.
            return ToolResult(True, data={"note": "already executed", "summary": previous.get("result_summary")},
                              summary=previous.get("result_summary") or "", tool_execution_id=previous["id"], deduplicated=True)

        exec_id = ids.tool_execution_id()
        safe_args = filter_sensitive(arguments)
        base_event = {
            "tool_execution_id": exec_id, "tool_name": name, "task_id": ctx.task_id,
            "requires_approval": requires_approval, "arguments_summary": safe_args,
        }
        row = {
            "id": exec_id, "organization_id": ctx.organization_id, "project_id": ctx.project_id, "session_id": ctx.session_id,
            "task_id": ctx.task_id, "tool_name": name, "arguments": safe_args, "status": "requested",
            "approval_status": "pending" if requires_approval else "not_required",
            "idempotency_key": key if previous is None else None, "trace_id": ctx.trace_id,
        }
        await self._audit.insert(row)
        await emit(TaskEventType.TOOL_REQUESTED, base_event)

        if requires_approval:
            await emit(TaskEventType.WAITING_FOR_TOOL, {})
            decision = await self._await_approval(exec_id, ctx)
            if decision != "approved":
                code = {"denied": "approval_denied", "timeout": "approval_timeout", "cancelled": "task_cancelled"}[decision]
                error = {"code": code, "message": f"'{name}' was not approved ({decision})", "retryable": False}
                await self._audit.update(ctx.organization_id, exec_id, status="denied", approval_status=decision, error=error)
                await self._audit.audit(ctx.organization_id, ctx.project_id, "user", "tool.denied", name, decision, {"tool_execution_id": exec_id, "task_id": ctx.task_id})
                TOOL_CALLS.labels(tool=name, status="denied").inc()
                await emit(TaskEventType.TOOL_DENIED, {**base_event, "error": error})
                if decision != "cancelled":
                    await emit(TaskEventType.RESUMED, {})
                return ToolResult(False, error=error, tool_execution_id=exec_id)
            await self._audit.update(ctx.organization_id, exec_id, status="approved", approval_status="approved")
            await self._audit.audit(ctx.organization_id, ctx.project_id, "user", "tool.approved", name, "ok", {"tool_execution_id": exec_id, "task_id": ctx.task_id})
            await emit(TaskEventType.TOOL_APPROVED, base_event)
            await emit(TaskEventType.RESUMED, {})

        await self._audit.update(ctx.organization_id, exec_id, status="running")
        await emit(TaskEventType.TOOL_STARTED, base_event)
        started = time.perf_counter()
        result = await self._run(spec, arguments, ctx)
        duration_ms = int((time.perf_counter() - started) * 1000)
        result.tool_execution_id = exec_id

        if result.ok:
            result.data = filter_sensitive(result.data)
            encoded = json.dumps(result.data, default=str)
            if len(encoded.encode()) > spec.max_result_bytes:
                result = ToolResult(
                    False, tool_execution_id=exec_id,
                    error={"code": "result_too_large", "retryable": False,
                           "message": f"result is {len(encoded.encode())} bytes; limit is {spec.max_result_bytes}. Narrow the request."},
                )
        status = "completed" if result.ok else "failed"
        await self._audit.update(
            ctx.organization_id, exec_id, status=status, result_summary=(result.summary or "")[:1000] if result.ok else None,
            error=result.error, duration_ms=duration_ms, completed_at=_now(),
        )
        await self._audit.audit(
            ctx.organization_id, ctx.project_id, "reasoning-agent", f"tool.{status}", name, "ok" if result.ok else "error",
            {"tool_execution_id": exec_id, "task_id": ctx.task_id, "duration_ms": duration_ms, "side_effect": spec.side_effect},
        )
        TOOL_CALLS.labels(tool=name, status=status).inc()
        await emit(
            TaskEventType.TOOL_COMPLETED if result.ok else TaskEventType.TOOL_FAILED,
            {**base_event, "duration_ms": duration_ms, "result_summary": (result.summary or "")[:300] if result.ok else None, "error": result.error},
        )
        if result.ok:
            self._completed[key] = result
            if len(self._completed) > 512:
                self._completed.pop(next(iter(self._completed)))
        return result

    async def _run(self, spec: ToolSpec, arguments: dict[str, Any], ctx: ToolContext) -> ToolResult:
        # A side effect is retried only if the tool was registered with max_retries > 0.
        attempts = 1 + max(spec.max_retries, 0)
        last: ToolResult | None = None
        for attempt in range(attempts):
            with span("tool.execute", tool=spec.name, attempt=attempt + 1):
                try:
                    last = await asyncio.wait_for(spec.handler(arguments, ctx), spec.timeout_ms / 1000)
                except TimeoutError:
                    last = ToolResult(False, error={"code": "tool_timeout", "message": f"'{spec.name}' exceeded {spec.timeout_ms} ms", "retryable": True})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - tool failures are data for the agent
                    log.exception("tool_failed", tool=spec.name)
                    last = ToolResult(False, error={"code": "tool_error", "message": f"{type(exc).__name__}: {exc}"[:300], "retryable": False})
            if last.ok or not (last.error or {}).get("retryable"):
                break
            await asyncio.sleep(min(0.2 * (attempt + 1), 1.0))
        assert last is not None
        return last

    async def _await_approval(self, exec_id: str, ctx: ToolContext) -> str:
        deadline = time.monotonic() + self._approval_timeout_ms / 1000
        while time.monotonic() < deadline:
            decision = await self._kv.get(approval_key(exec_id))
            if decision in ("approved", "denied"):
                return decision
            if ctx.task_id and await is_task_cancelled(self._kv, ctx.task_id, ctx.task_version):
                return "cancelled"
            await asyncio.sleep(self._approval_poll_s)
        return "timeout"

    async def _refuse(self, name: str, arguments: dict[str, Any], ctx: ToolContext, code: str, message: str) -> ToolResult:
        exec_id = ids.tool_execution_id()
        error = {"code": code, "message": message, "retryable": False}
        await self._audit.insert(
            {
                "id": exec_id, "organization_id": ctx.organization_id, "project_id": ctx.project_id, "session_id": ctx.session_id,
                "task_id": ctx.task_id, "tool_name": name[:120], "arguments": filter_sensitive(arguments), "status": "rejected",
                "approval_status": "not_required", "error": error, "trace_id": ctx.trace_id,
            }
        )
        await self._audit.audit(ctx.organization_id, ctx.project_id, "reasoning-agent", "tool.rejected", name[:120], code,
                                {"tool_execution_id": exec_id, "task_id": ctx.task_id, "message": message})
        TOOL_CALLS.labels(tool=name if name in self._specs else "unregistered", status="rejected").inc()
        log.warning("tool_rejected", tool=name, code=code, task_id=ctx.task_id)
        return ToolResult(False, error=error, tool_execution_id=exec_id)


def _digest(arguments: dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _now():
    from duplex_contracts.envelope import utcnow

    return utcnow()
