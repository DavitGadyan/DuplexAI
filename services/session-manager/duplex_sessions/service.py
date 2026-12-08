"""Session lifecycle service behind the REST API (spec §6, §13).

Creating a session validates everything that can be validated up front: the
project and agent belong to the caller's organisation, tenant and global
concurrency limits hold, and the requested mode and features are actually
supported by the locally hosted models in the active profile. Capability
problems come back as actionable configuration errors, not runtime surprises.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from duplex_contracts.envelope import utcnow
from duplex_contracts.providers import ConfigurationError
from duplex_contracts.session import (
    SessionCreateRequest,
    SessionCreateResponse,
    SessionMode,
    SessionStatus,
    SessionTokenResponse,
    SessionView,
    TransportInfo,
)
from duplex_core import ids
from duplex_core.config import PlatformConfig, Settings
from duplex_core.db import Database, repo
from duplex_core.security import issue_session_token
from duplex_models import MODE_REQUIREMENTS, ModelGateway


@dataclass(frozen=True)
class Principal:
    organization_id: str
    key_id: str
    role: str = "admin"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint

    def body(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "hint": self.hint}}


def session_view(row) -> SessionView:
    return SessionView(
        session_id=row.id,
        organization_id=row.organization_id,
        project_id=row.project_id,
        agent_id=row.agent_id,
        agent_version=row.agent_version,
        conversation_id=row.conversation_id,
        channel=row.channel,
        transport=row.transport,
        mode=SessionMode(row.mode),
        effective_mode=SessionMode(row.effective_mode),
        status=SessionStatus(row.status),
        provider_refs=row.provider_refs,
        context=row.context,
        consent=row.consent,
        recording_enabled=row.recording_enabled,
        last_sequence=row.last_sequence,
        created_at=row.created_at,
        activated_at=row.activated_at,
        ended_at=row.ended_at,
        end_reason=row.end_reason,
    )


class SessionService:
    def __init__(self, db: Database, gateway: ModelGateway, config: PlatformConfig, settings: Settings):
        self._db = db
        self._gateway = gateway
        self._config = config
        self._settings = settings

    async def create(self, principal: Principal, req: SessionCreateRequest) -> SessionCreateResponse:
        if req.recording.enabled:
            raise ApiError(
                422, "recording_not_available",
                "audio recording is not implemented in this build; sessions run with recording disabled.",
                "Send recording.enabled=false. Transcripts and events are still stored subject to retention.",
            )
        async with self._db.session() as s:
            try:
                await repo.get_project(s, principal.organization_id, req.project_id)
                agent, agent_config = await repo.get_agent_config(s, principal.organization_id, req.agent_id)
            except repo.NotFound as exc:
                raise ApiError(404, "not_found", str(exc)) from exc
            if agent.project_id != req.project_id:
                raise ApiError(404, "not_found", f"agent '{req.agent_id}' not found")

            limits = self._config.sessions
            if await repo.count_live_sessions(s, principal.organization_id) >= limits.max_sessions_per_org:
                raise ApiError(429, "session_limit", f"organisation already has {limits.max_sessions_per_org} live sessions", "End a session or raise sessions.max_sessions_per_org.")
            if await repo.count_live_sessions(s) >= limits.max_sessions_total:
                raise ApiError(503, "capacity", "the deployment is at its configured session capacity", "Try again shortly.")

            fallback = agent_config.get("fallback_mode")
            try:
                effective, reason = self._gateway.resolve_mode(
                    req.mode,
                    fallback=SessionMode(fallback) if fallback else None,
                    features=agent_config.get("features") or {},
                )
            except ConfigurationError as exc:
                raise ApiError(422, exc.code, exc.message, exc.hint) from exc

            consent = req.consent.model_dump(mode="json")
            if req.consent.listening_consent or req.consent.recording_consent:
                consent["granted_at"] = utcnow().isoformat()
                consent["granted_by"] = req.consent.granted_by or req.participant_identity or "participant"

            session_id, conversation_id = ids.session_id(), ids.conversation_id()
            provider_refs = {
                key: self._gateway.profile[key] for key in MODE_REQUIREMENTS[effective] if key in self._gateway.profile
            }
            provider_refs["profile"] = self._gateway.profile_name
            row = await repo.create_session(
                s,
                id=session_id,
                organization_id=principal.organization_id,
                project_id=req.project_id,
                agent_id=agent.id,
                agent_version=agent.current_version,
                conversation_id=conversation_id,
                channel=req.channel,
                transport="websocket",
                mode=req.mode.value,
                effective_mode=effective.value,
                status=SessionStatus.CREATED.value,
                provider_refs=provider_refs,
                context={**req.context, "language": req.voice.language, "voice": req.voice.voice},
                consent=consent,
                recording_enabled=False,
                last_sequence=0,
            )
            app_role = str(req.context.get("user_role", "user"))[:40]
            participant = await repo.add_participant(s, principal.organization_id, session_id, "user", req.participant_identity, app_role)
            await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "session.created", session_id, "ok",
                             {"mode": req.mode.value, "effective_mode": effective.value, "fallback_reason": reason}, req.project_id)

        token, expires_at = issue_session_token(
            self._settings.duplex_jwt_secret,
            session_id=session_id, organization_id=principal.organization_id, project_id=req.project_id,
            participant_id=participant.id, role=app_role, ttl_s=self._config.sessions.token_ttl_s,
        )
        return SessionCreateResponse(
            session_id=session_id,
            conversation_id=conversation_id,
            status=SessionStatus(row.status),
            mode=req.mode,
            effective_mode=effective,
            fallback_reason=reason,
            transport=TransportInfo(connection_url=self._settings.duplex_public_ws_url),
            client_token=token,
            expires_at=expires_at,
        )

    async def get(self, principal: Principal, session_id: str) -> SessionView:
        async with self._db.session() as s:
            try:
                return session_view(await repo.get_session(s, principal.organization_id, session_id))
            except repo.NotFound as exc:
                raise ApiError(404, "not_found", str(exc)) from exc

    async def list(self, principal: Principal, project_id: str | None, limit: int, status: str | None = None) -> list[SessionView]:
        async with self._db.session() as s:
            return [session_view(r) for r in await repo.list_sessions(s, principal.organization_id, project_id, limit, status)]

    async def issue_token(self, principal: Principal, session_id: str) -> SessionTokenResponse:
        async with self._db.session() as s:
            try:
                row = await repo.get_session(s, principal.organization_id, session_id)
            except repo.NotFound as exc:
                raise ApiError(404, "not_found", str(exc)) from exc
            if row.status in (SessionStatus.COMPLETED.value, SessionStatus.FAILED.value, SessionStatus.ENDING.value):
                raise ApiError(409, "session_ended", "the session has ended; create a new one")
            participants = await repo.list_participants(s, principal.organization_id, session_id)
            participant = next((p for p in participants if p.role == "user"), None)
            if participant is None:
                participant = await repo.add_participant(s, principal.organization_id, session_id, "user", None, "user")
        token, expires_at = issue_session_token(
            self._settings.duplex_jwt_secret,
            session_id=session_id, organization_id=principal.organization_id, project_id=row.project_id,
            participant_id=participant.id, role=participant.app_role, ttl_s=self._config.sessions.token_ttl_s,
        )
        return SessionTokenResponse(session_id=session_id, client_token=token, expires_at=expires_at)

    async def mark_ended(self, principal: Principal, session_id: str, reason: str) -> SessionView:
        """End a session that has no live runtime (never joined, or its process is gone)."""
        async with self._db.session() as s:
            try:
                row = await repo.get_session(s, principal.organization_id, session_id)
            except repo.NotFound as exc:
                raise ApiError(404, "not_found", str(exc)) from exc
            if row.status not in (SessionStatus.COMPLETED.value, SessionStatus.FAILED.value):
                await repo.update_session(
                    s, principal.organization_id, session_id, status=SessionStatus.COMPLETED.value, ended_at=utcnow(), end_reason=reason
                )
                await s.refresh(row)
            return session_view(row)

    async def delete(self, principal: Principal, session_id: str) -> None:
        async with self._db.session() as s:
            try:
                await repo.delete_session(s, principal.organization_id, session_id)
            except repo.NotFound as exc:
                raise ApiError(404, "not_found", str(exc)) from exc
            await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "session.deleted", session_id)
