"""Common session behaviour shared by every execution mode (spec §2.3 #2: voice
modes are interchangeable behind one session contract).

A session object outlives individual connections. A client may disconnect and
re-attach within the recovery window and receives every durable event it
missed. Transport is an injected port: the same session runs behind the
WebSocket gateway, a test harness, or a future WebRTC adapter.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from duplex_agent_contracts import AgentTarget
from duplex_contracts.actions import ActionSpec
from duplex_contracts.envelope import EventEnvelope, utcnow
from duplex_contracts.events import (
    AgentState,
    AppEvent,
    ErrorPayload,
    SessionConnected,
    SessionCreated,
    SessionEnded,
)
from duplex_contracts.session import SessionMode, SessionStatus
from duplex_contracts.ws import AppEventMessage, ClientMessage, Ping, PlaybackProgress, TaskCancel
from duplex_core.bus import TaskBus
from duplex_core.config import PlatformConfig
from duplex_core.kv import KV, rate_limit_ok
from duplex_core.logging import get_logger
from duplex_core.telemetry import ACTIVE_SESSIONS, APP_EVENTS, AUDIO_SECONDS, PROVIDER_ERRORS, RECONNECTS
from duplex_models import ModelGateway, VoicePriority
from duplex_sessions.events import SessionEventLog, SessionIdentity
from duplex_sessions.store import SessionStore

log = get_logger("session")

MAX_CONTEXT_BYTES = 4000


class Transport(Protocol):
    async def send_event(self, envelope: EventEnvelope) -> None: ...
    async def send_audio(self, frame: bytes) -> None: ...
    async def close(self, code: int, reason: str) -> None: ...


@dataclass
class AgentRuntimeConfig:
    """The part of an agent version's configuration the runtime acts on."""

    name: str = "Duplex"
    persona: str | None = None
    fallback_mode: SessionMode | None = None
    features: dict[str, bool] = field(default_factory=dict)
    pages: dict[str, str] = field(default_factory=dict)
    allowed_tools: list[str] = field(default_factory=list)
    background_agent: AgentTarget = field(default_factory=AgentTarget)
    voice: str | None = None
    language: str = "en"
    greeting: str | None = None
    task_deadline_ms: int | None = None

    @classmethod
    def from_config(cls, name: str, config: dict[str, Any]) -> AgentRuntimeConfig:
        fallback = config.get("fallback_mode")
        return cls(
            name=name,
            persona=config.get("persona"),
            fallback_mode=SessionMode(fallback) if fallback else None,
            features=dict(config.get("features") or {}),
            pages=dict(config.get("pages") or {}),
            allowed_tools=list(config.get("allowed_tools") or []),
            background_agent=AgentTarget.model_validate(config.get("background_agent") or {}),
            voice=config.get("voice"),
            language=config.get("language", "en"),
            greeting=config.get("greeting"),
            task_deadline_ms=config.get("task_deadline_ms"),
        )


@dataclass
class SessionContext:
    identity: SessionIdentity
    mode: SessionMode
    agent: AgentRuntimeConfig
    app_context: dict[str, Any] = field(default_factory=dict)
    participant_id: str = "participant"
    role: str = "user"
    language: str = "en"
    voice: str | None = None
    consent: dict[str, Any] = field(default_factory=dict)
    requested_mode: SessionMode | None = None
    fallback_reason: str | None = None
    channel: str = "web"


@dataclass
class SessionDeps:
    events: SessionEventLog
    store: SessionStore
    bus: TaskBus
    kv: KV
    gateway: ModelGateway
    config: PlatformConfig
    priority: VoicePriority
    action_specs: dict[str, ActionSpec] | None = None


class BaseSession:
    mode_label = "base"

    def __init__(self, ctx: SessionContext, deps: SessionDeps):
        self.ctx = ctx
        self.deps = deps
        self.identity = ctx.identity
        self.events = deps.events
        self.store = deps.store
        self.config = deps.config
        self.state = "idle"
        self.ended = False
        self.transport: Transport | None = None
        self.app_context: dict[str, Any] = dict(ctx.app_context)
        self.in_audio_ms = 0.0
        self.out_audio_ms = 0.0
        self._audio_on = False
        self._attached_once = False
        self._recovery: asyncio.Task | None = None
        self._idle_watch: asyncio.Task | None = None
        self._last_activity = time.monotonic()
        self._end_lock = asyncio.Lock()
        self.on_ended: list = []

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self.events.start()
        ACTIVE_SESSIONS.labels(mode=self.ctx.mode.value).inc()
        self._idle_watch = asyncio.create_task(self._idle_loop())

    async def attach(self, transport: Transport, last_sequence: int | None = None) -> None:
        """Bind a connection. Replays missed durable events when ``last_sequence`` is given."""
        if self.ended:
            raise RuntimeError("session has ended")
        old = self.transport
        if old is not None and old is not transport:
            from duplex_contracts.ws import CLOSE_REPLACED

            self.events.attach(None)
            with contextlib.suppress(Exception):
                await old.close(CLOSE_REPLACED, "replaced by a newer connection")
        if self._recovery:
            self._recovery.cancel()
            self._recovery = None
        resumed = self._attached_once
        replayed_from = None
        if resumed and last_sequence is not None:
            # Replay straight to the new transport before live events resume.
            replayed_from = last_sequence
            for envelope in await self.events.replay(last_sequence):
                await transport.send_event(envelope)
        self.transport = transport
        self.events.attach(transport.send_event)
        if not resumed and self.events.sequence == 0:
            await self.events.emit(
                "session.created",
                SessionCreated(
                    mode=(self.ctx.requested_mode or self.ctx.mode).value, effective_mode=self.ctx.mode.value,
                    channel=self.ctx.channel, fallback_reason=self.ctx.fallback_reason,
                ),
                source="session-manager",
            )
        self._attached_once = True
        self._touch()
        if resumed:
            RECONNECTS.inc()
        await self.store.update_session(
            status=SessionStatus.ACTIVE.value, **({} if resumed else {"activated_at": utcnow()})
        )
        await self.events.emit(
            "session.reconnected" if resumed else "session.connected",
            SessionConnected(participant_id=self.ctx.participant_id, role=self.ctx.role, resumed=resumed, replayed_from=replayed_from),
            source="realtime-gateway",
        )
        await self.events.emit("agent.state", AgentState(state=self.state))  # type: ignore[arg-type]
        await self.on_attached(resumed)

    async def detach(self, transport: Transport | None = None) -> None:
        """Connection lost. State is kept for the recovery window (spec §16.2)."""
        if transport is not None and transport is not self.transport:
            return  # an older connection closing after it was replaced
        self.transport = None
        self.events.attach(None)
        self._audio_on = False
        if self.ended:
            return
        await self.on_detached()
        await self.store.update_session(status=SessionStatus.RECONNECTING.value)
        window = self.config.sessions.recovery_window_s
        self._recovery = asyncio.create_task(self._recovery_timeout(window))

    async def _recovery_timeout(self, window_s: int) -> None:
        await asyncio.sleep(window_s)
        await self.end("recovery_window_expired")

    async def _idle_loop(self) -> None:
        limit = self.config.voice.idle_timeout_s
        while not self.ended:
            await asyncio.sleep(min(limit, 15))
            if self.transport is not None and time.monotonic() - self._last_activity > limit:
                await self.end("idle_timeout")
                return

    def _touch(self) -> None:
        self._last_activity = time.monotonic()

    async def end(self, reason: str) -> None:
        async with self._end_lock:
            if self.ended:
                return
            self.ended = True
            current = asyncio.current_task()
            for t in (self._recovery, self._idle_watch):
                if t and t is not current:
                    t.cancel()
            await self.store.update_session(status=SessionStatus.ENDING.value)
            with contextlib.suppress(Exception):
                await self.on_ending(reason)
            await self.events.emit("session.ended", SessionEnded(reason=reason), source="session-manager")
            if self.in_audio_ms:
                AUDIO_SECONDS.labels(direction="in").inc(self.in_audio_ms / 1000)
                await self.store.record_usage("audio_in_s", round(self.in_audio_ms / 1000, 2), "seconds")
            if self.out_audio_ms:
                AUDIO_SECONDS.labels(direction="out").inc(self.out_audio_ms / 1000)
                await self.store.record_usage("audio_out_s", round(self.out_audio_ms / 1000, 2), "seconds")
            await self.events.close()
            await self.store.update_session(status=SessionStatus.COMPLETED.value, ended_at=utcnow(), end_reason=reason)
            ACTIVE_SESSIONS.labels(mode=self.ctx.mode.value).dec()
            transport, self.transport = self.transport, None
            self.events.attach(None)
            if transport is not None:
                from duplex_contracts.ws import CLOSE_SESSION_ENDED

                with contextlib.suppress(Exception):
                    await transport.close(CLOSE_SESSION_ENDED, reason)
            for callback in self.on_ended:
                with contextlib.suppress(Exception):
                    callback(self)

    # ------------------------------------------------------------------ inbound

    async def on_message(self, msg: ClientMessage) -> None:
        self._touch()
        if isinstance(msg, Ping):
            return  # answered by the transport
        if isinstance(msg, AppEventMessage):
            await self._on_app_event(msg)
        elif isinstance(msg, TaskCancel):
            await self.on_task_cancel(msg.task_id)
        elif isinstance(msg, PlaybackProgress):
            await self.on_playback_progress(msg)
        else:
            await self.on_client_message(msg)

    async def on_audio(self, sequence: int, pcm: bytes) -> None:
        raise NotImplementedError

    async def _on_app_event(self, msg: AppEventMessage) -> None:
        limit = self.config.sessions.max_app_events_per_minute
        if not await rate_limit_ok(self.deps.kv, f"app:{self.identity.session_id}", limit):
            await self.emit_error("rate_limited", "too many application events; slow down", retryable=True, component="client")
            return
        APP_EVENTS.labels(name=msg.name).inc()
        payload = msg.payload
        if msg.name == "app.page_changed":
            self._merge_context({"page": str(payload.get("path") or payload.get("page") or "")[:200]})
        elif msg.name == "app.user_selection":
            self._merge_context({"selection": payload})
        elif msg.name == "app.form_updated":
            forms = dict(self.app_context.get("forms") or {})
            forms[str(payload.get("form_id", "form"))[:80]] = payload.get("values", payload)
            self._merge_context({"forms": forms})
        elif msg.name == "app.context_updated":
            self._merge_context(payload)
        await self.events.emit("app.event", AppEvent(name=msg.name, payload=payload), source="client")
        await self.on_app_event(msg.name, payload)

    def _merge_context(self, update: dict[str, Any]) -> None:
        import json

        merged = {**self.app_context, **update}
        # Bounded: application context is prompt input, not a dumping ground.
        while len(json.dumps(merged, default=str)) > MAX_CONTEXT_BYTES and merged:
            merged.pop(next(iter(merged)))
        self.app_context = merged

    def context_snapshot(self) -> dict[str, Any]:
        return dict(self.app_context)

    # ------------------------------------------------------------------ helpers

    async def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            await self.events.emit("agent.state", AgentState(state=state))  # type: ignore[arg-type]

    async def emit_error(self, code: str, message: str, *, retryable: bool = False, component: str | None = None) -> None:
        await self.events.emit(
            "error", ErrorPayload(code=code, message=message[:500], retryable=retryable, component=component), source=component or "voice-agent"
        )

    async def provider_error(self, exc: Exception, component: str) -> None:
        """Provider failures are visible to the client and recoverable (spec §20)."""
        PROVIDER_ERRORS.labels(capability=component).inc()
        log.warning("provider_error", component=component, error=str(exc)[:200], session_id=self.identity.session_id)
        await self.emit_error(
            getattr(exc, "code", "provider_error"),
            getattr(exc, "message", str(exc)),
            retryable=getattr(exc, "retryable", True),
            component=component,
        )

    # ------------------------------------------------------------------ hooks for subclasses

    async def on_attached(self, resumed: bool) -> None:  # noqa: B027
        return None

    async def on_detached(self) -> None:  # noqa: B027
        return None

    async def on_ending(self, reason: str) -> None:  # noqa: B027
        return None

    async def on_client_message(self, msg: ClientMessage) -> None:  # noqa: B027
        return None

    async def on_app_event(self, name: str, payload: dict[str, Any]) -> None:  # noqa: B027
        return None

    async def on_task_cancel(self, task_id: str) -> None:  # noqa: B027
        return None

    async def on_playback_progress(self, msg: PlaybackProgress) -> None:  # noqa: B027
        return None
