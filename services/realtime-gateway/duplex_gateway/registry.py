"""Registry of live sessions in this gateway process.

A live session is created on the first authenticated join and kept until it
ends (explicit end, idle timeout, or recovery window expiry). The registry also
builds the session's dependencies from its database row, so a session whose
gateway process restarted can be re-attached: the event sequence continues
from the persisted value and recent turns are reloaded as conversation history.

One gateway process owns a session. Running several gateways requires session
affinity at the load balancer (spec §16.1).
"""

from __future__ import annotations

import asyncio
from typing import Any

from duplex_contracts.session import SessionMode, SessionStatus
from duplex_core.bus import TaskBus
from duplex_core.config import PlatformConfig
from duplex_core.db import Database, repo
from duplex_core.kv import KV
from duplex_core.logging import get_logger
from duplex_core.security import SessionClaims
from duplex_models import ModelGateway, VoicePriority
from duplex_sessions.events import SessionEventLog, SessionIdentity
from duplex_sessions.store import PgSessionStore
from duplex_voice.actions import specs_from_rows
from duplex_voice.base import AgentRuntimeConfig, BaseSession, SessionContext, SessionDeps
from duplex_voice.listener import ListenerSession
from duplex_voice.session import VoiceSession
from duplex_voice.v2v import NativeV2VSession

log = get_logger("registry")

SESSION_CLASSES: dict[SessionMode, type[BaseSession]] = {
    SessionMode.CASCADED: VoiceSession,
    SessionMode.HYBRID: VoiceSession,
    SessionMode.LISTENER: ListenerSession,
    SessionMode.NATIVE_V2V: NativeV2VSession,
}


class SessionGone(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SessionRegistry:
    def __init__(self, *, db: Database, bus: TaskBus, kv: KV, gateway: ModelGateway, config: PlatformConfig):
        self._db = db
        self._bus = bus
        self._kv = kv
        self._gateway = gateway
        self._config = config
        self._sessions: dict[str, BaseSession] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Serialises "count live sessions, then add one": without it, joins that arrive
        # together all pass the limit check before any of them is counted.
        self._admission = asyncio.Lock()

    def get(self, session_id: str) -> BaseSession | None:
        return self._sessions.get(session_id)

    def live(self) -> list[BaseSession]:
        return list(self._sessions.values())

    async def get_or_create(self, claims: SessionClaims) -> BaseSession:
        lock = self._locks.setdefault(claims.session_id, asyncio.Lock())
        async with lock:
            existing = self._sessions.get(claims.session_id)
            if existing is not None and not existing.ended:
                if existing.identity.organization_id != claims.organization_id:
                    raise SessionGone("not_found")
                return existing
            # Admission control at the point a session becomes live. Creating a session only
            # reserves an ID, so a burst of creations is limited here, where it would cost capacity.
            limits = self._config.sessions
            async with self._admission:
                live = [s for s in self._sessions.values() if not s.ended]
                if sum(1 for s in live if s.identity.organization_id == claims.organization_id) >= limits.max_sessions_per_org:
                    raise SessionGone("session_limit")
                if len(live) >= limits.max_sessions_total:
                    raise SessionGone("capacity")
                session = await self._build(claims)
                self._sessions[claims.session_id] = session
                session.on_ended.append(self._forget)
            await session.start()
            return session

    def _forget(self, session: BaseSession) -> None:
        self._sessions.pop(session.identity.session_id, None)
        self._locks.pop(session.identity.session_id, None)

    async def _build(self, claims: SessionClaims) -> BaseSession:
        async with self._db.session() as s:
            try:
                # Scoped to the token's organisation: a token cannot open another tenant's session.
                row = await repo.get_session(s, claims.organization_id, claims.session_id)
            except repo.NotFound as exc:
                raise SessionGone("not_found") from exc
            if row.status in (SessionStatus.COMPLETED.value, SessionStatus.FAILED.value, SessionStatus.ENDING.value):
                raise SessionGone("session_ended")
            agent, agent_config = await repo.get_agent_config(s, claims.organization_id, row.agent_id, row.agent_version)
            action_rows = await repo.list_actions(s, claims.organization_id, row.project_id)
            turns = await repo.list_turns(s, claims.organization_id, row.id) if row.last_sequence else []
            await repo.update_session(s, claims.organization_id, row.id, status=SessionStatus.CONNECTING.value)

        identity = SessionIdentity(row.organization_id, row.project_id, row.id, row.conversation_id)
        store = PgSessionStore(self._db, organization_id=row.organization_id, project_id=row.project_id, session_id=row.id)
        events = SessionEventLog(identity, store, start_sequence=row.last_sequence)
        context: dict[str, Any] = dict(row.context or {})
        language = str(context.pop("language", None) or agent_config.get("language") or self._config.voice.default_language)
        voice = context.pop("voice", None)
        effective = SessionMode(row.effective_mode)
        ctx = SessionContext(
            identity=identity,
            mode=effective,
            agent=AgentRuntimeConfig.from_config(agent.name, agent_config),
            app_context=context,
            participant_id=claims.participant_id,
            role=claims.role,
            language=language,
            voice=voice,
            consent=dict(row.consent or {}),
            requested_mode=SessionMode(row.mode),
            fallback_reason=(
                f"{row.mode} is unavailable in this deployment; running {row.effective_mode}" if row.mode != row.effective_mode else None
            ),
            channel=row.channel,
        )
        deps = SessionDeps(
            events=events, store=store, bus=self._bus, kv=self._kv, gateway=self._gateway, config=self._config,
            priority=VoicePriority(self._kv),
            # A project with no stored definitions gets the platform defaults.
            action_specs=specs_from_rows(list(action_rows)) if action_rows else None,
        )
        session = SESSION_CLASSES[effective](ctx, deps)
        history = getattr(session, "history", None)
        if history is not None:
            for turn in turns[-history.maxlen :]:
                if turn.text:
                    history.append({"role": turn.role, "text": turn.text})
        return session

    async def end(self, session_id: str, reason: str) -> bool:
        session = self._sessions.get(session_id)
        if session is None:
            return False
        await session.end(reason)
        return True

    async def shutdown(self) -> None:
        for session in list(self._sessions.values()):
            try:
                await session.end("server_shutdown")
            except Exception:  # noqa: BLE001
                log.exception("session_end_failed", session_id=session.identity.session_id)
