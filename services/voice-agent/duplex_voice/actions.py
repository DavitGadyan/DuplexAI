"""Action router: the only path from an agent to the client application (spec §5).

Enforced here, centrally, for every action regardless of which agent proposed it:

1. the name must be registered and enabled for the project;
2. the payload must validate against that action's JSON Schema;
3. the participant's role must be permitted;
4. consequential actions wait for explicit user confirmation;
5. retries are deduplicated by idempotency key;
6. request, validation outcome, execution and result are all recorded.

An agent can therefore never make the client run arbitrary code: it can only
name a registered action with a payload of the declared shape.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import jsonschema
from duplex_contracts.actions import DEFAULT_ACTIONS, ActionSpec
from duplex_contracts.events import (
    ActionBody,
    AgentAction,
    AgentActionRejected,
    AppActionCompleted,
    AppActionFailed,
)
from duplex_core import ids
from duplex_core.logging import get_logger
from duplex_core.telemetry import ACTIONS
from duplex_sessions.events import SessionEventLog
from duplex_sessions.store import SessionStore

log = get_logger("actions")

Origin = Literal["voice_agent", "reasoning_agent", "system"]
ConfirmationCallback = Callable[[bool], Awaitable[None]]


@dataclass
class PendingConfirmation:
    action_id: str
    title: str
    kind: Literal["action", "tool"]
    # kind == "action": the wrapped consequential action released on approval.
    wrapped: tuple[str, dict[str, Any], Origin, str | None, str | None] | None = None
    # kind == "tool": called with the decision; the Tool Gateway does the rest.
    on_decision: ConfirmationCallback | None = None
    task_id: str | None = None


@dataclass
class _Sent:
    action_id: str
    name: str
    outcome: str = "pending"
    result: dict[str, Any] = field(default_factory=dict)


def specs_from_rows(rows: list[Any]) -> dict[str, ActionSpec]:
    """Project-level action definitions (``action_definitions`` rows) as specs."""
    return {
        r.name: ActionSpec(
            name=r.name,
            description=r.description,
            payload_schema=r.payload_schema,
            kind=r.kind,
            requires_confirmation=r.requires_confirmation,
            allowed_roles=tuple(r.allowed_roles or ()),
        )
        for r in rows
        if r.enabled
    }


class ActionRouter:
    def __init__(
        self,
        events: SessionEventLog,
        store: SessionStore,
        *,
        specs: dict[str, ActionSpec] | None = None,
        role: str = "user",
        max_remembered: int = 512,
    ):
        self._events = events
        self._store = store
        self._specs = specs if specs is not None else {a.name: a for a in DEFAULT_ACTIONS}
        self._validators = {
            name: jsonschema.Draft202012Validator(spec.payload_schema) for name, spec in self._specs.items()
        }
        self._role = role
        self._by_key: OrderedDict[str, str] = OrderedDict()
        self._sent: OrderedDict[str, _Sent] = OrderedDict()
        self._max = max_remembered
        self.pending: OrderedDict[str, PendingConfirmation] = OrderedDict()

    @property
    def registered(self) -> list[str]:
        return sorted(self._specs)

    # ------------------------------------------------------------------ agent -> app

    async def dispatch(
        self,
        name: str,
        payload: dict[str, Any],
        *,
        origin: Origin = "voice_agent",
        turn_id: str | None = None,
        task_id: str | None = None,
        idempotency_key: str | None = None,
        confirmed: bool = False,
    ) -> str | None:
        """Validate and send an action. Returns the action ID, or ``None`` if rejected.

        For a consequential action the returned ID is that of the confirmation
        request; the action itself is sent only after the user approves.
        """
        spec = self._specs.get(name)
        if spec is None:
            return await self._reject(name, "unregistered", f"'{name}' is not a registered action", origin, turn_id, task_id)
        errors = sorted(self._validators[name].iter_errors(payload), key=lambda e: list(e.path))
        if errors:
            detail = "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:3])
            return await self._reject(name, "schema_invalid", detail[:400], origin, turn_id, task_id)
        if spec.allowed_roles and self._role not in spec.allowed_roles:
            return await self._reject(
                name, "not_permitted", f"role '{self._role}' may not trigger '{name}'", origin, turn_id, task_id
            )

        key = idempotency_key or self._derive_key(name, payload, turn_id, task_id)
        if key in self._by_key:
            ACTIONS.labels(name=name, outcome="deduplicated").inc()
            return self._by_key[key]

        if spec.requires_confirmation and not confirmed:
            action_id = await self.request_confirmation(
                title=f"Confirm: {spec.description.rstrip('.')}",
                message=f"The assistant wants to run '{name}'.",
                details=payload,
                kind="action",
                wrapped=(name, payload, origin, turn_id, task_id),
                turn_id=turn_id,
                task_id=task_id,
            )
            self._remember(key, action_id)
            return action_id

        action_id = ids.action_id()
        self._remember(key, action_id)
        self._sent[action_id] = _Sent(action_id, name)
        while len(self._sent) > self._max:
            self._sent.popitem(last=False)
        await self._events.emit(
            "agent.action",
            AgentAction(
                action_id=action_id,
                action=ActionBody(name=name, payload=payload),
                kind=spec.kind,
                requires_confirmation=False,
                idempotency_key=key,
                origin=origin,
            ),
            turn_id=turn_id,
            task_id=task_id,
            source=origin.replace("_", "-"),
        )
        ACTIONS.labels(name=name, outcome="sent").inc()
        await self._store.audit(origin, "action.requested", name, "ok", {"action_id": action_id, "kind": spec.kind, "task_id": task_id})
        return action_id

    async def request_confirmation(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, Any] | None = None,
        kind: Literal["action", "tool"] = "tool",
        wrapped: tuple[str, dict[str, Any], Origin, str | None, str | None] | None = None,
        on_decision: ConfirmationCallback | None = None,
        turn_id: str | None = None,
        task_id: str | None = None,
        tool_execution_id: str | None = None,
    ) -> str:
        action_id = ids.action_id()
        self.pending[action_id] = PendingConfirmation(
            action_id=action_id, title=title, kind=kind, wrapped=wrapped, on_decision=on_decision, task_id=task_id
        )
        payload: dict[str, Any] = {"title": title[:200], "message": message[:2000]}
        if details:
            payload["details"] = {k: details[k] for k in list(details)[:20]}
        await self._events.emit(
            "agent.action",
            AgentAction(
                action_id=action_id,
                action=ActionBody(name="ui.request_confirmation", payload=payload),
                kind="presentation",
                requires_confirmation=True,
                idempotency_key=f"confirm-{action_id}",
                origin="system",
                tool_execution_id=tool_execution_id,
            ),
            turn_id=turn_id,
            task_id=task_id,
            source="action-router",
        )
        ACTIONS.labels(name="ui.request_confirmation", outcome="sent").inc()
        await self._store.audit("system", "action.confirmation_requested", title[:200], "ok", {"action_id": action_id, "kind": kind, "task_id": task_id})
        return action_id

    async def _reject(self, name: str, reason: str, detail: str, origin: Origin, turn_id: str | None, task_id: str | None) -> None:
        log.warning("action_rejected", action=name, reason=reason, origin=origin)
        ACTIONS.labels(name=name if name in self._specs else "unregistered", outcome=f"rejected_{reason}").inc()
        await self._events.emit(
            "agent.action.rejected",
            AgentActionRejected(action_name=name[:120], reason=reason, detail=detail, origin=origin),  # type: ignore[arg-type]
            turn_id=turn_id,
            task_id=task_id,
            source="action-router",
        )
        await self._store.audit(origin, "action.rejected", name[:120], reason, {"detail": detail, "task_id": task_id})
        return None

    # ------------------------------------------------------------------ app -> agent

    def oldest_pending(self) -> PendingConfirmation | None:
        return next(iter(self.pending.values()), None)

    async def resolve_confirmation(self, action_id: str | None, approved: bool, decided_by: str = "user") -> PendingConfirmation | None:
        """Apply a user's yes/no. ``action_id=None`` resolves the oldest pending one (spoken answers)."""
        if action_id is None:
            pending = self.oldest_pending()
        else:
            pending = self.pending.get(action_id)
        if pending is None:
            return None
        del self.pending[pending.action_id]
        await self._store.audit(
            decided_by, "action.confirmed" if approved else "action.declined", pending.title[:200],
            "ok", {"action_id": pending.action_id, "kind": pending.kind, "task_id": pending.task_id},
        )
        ACTIONS.labels(name="ui.request_confirmation", outcome="approved" if approved else "declined").inc()
        if pending.kind == "action" and pending.wrapped and approved:
            name, payload, origin, turn_id, task_id = pending.wrapped
            await self.dispatch(
                name, payload, origin=origin, turn_id=turn_id, task_id=task_id,
                idempotency_key=f"confirmed-{pending.action_id}", confirmed=True,
            )
        if pending.on_decision:
            await pending.on_decision(approved)
        return pending

    async def cancel_pending_for_task(self, task_id: str) -> None:
        for action_id in [a for a, p in self.pending.items() if p.task_id == task_id]:
            await self.resolve_confirmation(action_id, False, decided_by="system")

    async def record_result(self, action_id: str, ok: bool, result: dict[str, Any] | None = None, error: str = "") -> bool:
        sent = self._sent.get(action_id)
        if sent is None or sent.outcome != "pending":
            return False  # unknown or duplicate report: ignore
        sent.outcome = "completed" if ok else "failed"
        if ok:
            await self._events.emit("app.action.completed", AppActionCompleted(action_id=action_id, result=result or {}), source="client")
        else:
            await self._events.emit("app.action.failed", AppActionFailed(action_id=action_id, error=error[:500]), source="client")
        ACTIONS.labels(name=sent.name, outcome=sent.outcome).inc()
        await self._store.audit("client", f"action.{sent.outcome}", sent.name, "ok" if ok else "error", {"action_id": action_id, "error": error[:200]})
        return True

    # ------------------------------------------------------------------ helpers

    def _remember(self, key: str, action_id: str) -> None:
        self._by_key[key] = action_id
        while len(self._by_key) > self._max:
            self._by_key.popitem(last=False)

    @staticmethod
    def _derive_key(name: str, payload: dict[str, Any], turn_id: str | None, task_id: str | None) -> str:
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
        return f"{task_id or turn_id or 'session'}:{name}:{digest}"
