"""Application state and request authentication."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from duplex_core.bus import TaskBus
from duplex_core.config import PlatformConfig, Settings
from duplex_core.db import Database, repo
from duplex_core.kv import KV, rate_limit_ok
from duplex_core.security import parse_api_key_prefix, verify_api_key
from duplex_gateway.registry import SessionRegistry
from duplex_models import ModelGateway
from duplex_sessions.service import ApiError, Principal, SessionService
from fastapi import Depends, Header, Request


@dataclass
class AppState:
    settings: Settings
    config: PlatformConfig
    db: Database
    kv: KV
    bus: TaskBus
    gateway: ModelGateway
    registry: SessionRegistry
    sessions: SessionService


def get_state(request: Request) -> AppState:
    return request.app.state.duplex


State = Annotated[AppState, Depends(get_state)]


async def require_principal(state: State, authorization: Annotated[str | None, Header()] = None) -> Principal:
    """Organisation-scoped API key in ``Authorization: Bearer dpx_...`` (spec §15.1)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthorized", "missing API key", "Send 'Authorization: Bearer <api key>'.")
    plaintext = authorization[7:].strip()
    prefix = parse_api_key_prefix(plaintext)
    if prefix is None:
        raise ApiError(401, "unauthorized", "malformed API key")
    async with state.db.session() as s:
        key = await repo.api_key_by_prefix(s, prefix)
        if key is None or not verify_api_key(plaintext, key.key_hash):
            raise ApiError(401, "unauthorized", "invalid API key")
        await repo.touch_api_key(s, key.id)
        principal = Principal(organization_id=key.organization_id, key_id=key.id, role=key.role)
    if not await rate_limit_ok(state.kv, f"api:{principal.key_id}", 600):
        raise ApiError(429, "rate_limited", "API rate limit exceeded", "Limit is 600 requests per minute per key.")
    return principal


Auth = Annotated[Principal, Depends(require_principal)]


def require_admin(principal: Auth) -> Principal:
    if principal.role != "admin":
        raise ApiError(403, "forbidden", "this operation needs an admin API key")
    return principal


Admin = Annotated[Principal, Depends(require_admin)]
