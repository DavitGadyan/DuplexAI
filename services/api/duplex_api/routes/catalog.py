"""Agents, providers (model registry), tools, actions and audit endpoints (spec §13.1, §12.4)."""

from __future__ import annotations

from typing import Any, Literal

import jsonschema
from duplex_contracts.actions import DEFAULT_ACTIONS
from duplex_contracts.providers import ConfigurationError, ModelRecord
from duplex_contracts.session import SessionMode
from duplex_core import ids
from duplex_core.db import models as m
from duplex_core.db import repo
from duplex_models import MODE_REQUIREMENTS
from duplex_sessions.service import ApiError
from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..deps import Admin, Auth, State

router = APIRouter(prefix="/v1", tags=["catalog"])


# --------------------------------------------------------------------------- agents


class AgentConfig(BaseModel):
    """Versioned agent configuration. Unknown keys are rejected so typos do not silently do nothing."""

    model_config = ConfigDict(extra="forbid")

    persona: str | None = Field(default=None, max_length=2000)
    default_mode: SessionMode = SessionMode.HYBRID
    fallback_mode: SessionMode | None = None
    features: dict[str, bool] = Field(default_factory=dict)
    pages: dict[str, str] = Field(default_factory=dict)
    allowed_tools: list[str] = Field(default_factory=list)
    background_agent: dict[str, Any] = Field(default_factory=dict)
    voice: str | None = None
    language: str = "en"
    greeting: str | None = Field(default=None, max_length=300)
    task_deadline_ms: int | None = Field(default=None, ge=1000, le=900_000)


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    name: str = Field(min_length=1, max_length=200)
    config: AgentConfig = Field(default_factory=AgentConfig)


class AgentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: AgentConfig | None = None


def _check_agent_config(state, config: AgentConfig) -> None:
    for path in config.pages.values():
        if not path.startswith("/"):
            raise ApiError(422, "invalid_agent_config", f"page path '{path}' must be a relative path starting with '/'")
    try:
        state.gateway.resolve_mode(config.default_mode, fallback=config.fallback_mode, features=config.features)
    except ConfigurationError as exc:
        raise ApiError(422, exc.code, exc.message, exc.hint) from exc
    endpoint = config.background_agent.get("endpoint")
    if endpoint:
        try:
            state.config.check_endpoint("background_agent", endpoint)
        except ConfigurationError as exc:
            raise ApiError(422, exc.code, exc.message, exc.hint) from exc


async def _agent_out(s, org_id: str, agent) -> dict[str, Any]:
    _, config = await repo.get_agent_config(s, org_id, agent.id)
    return {"agent_id": agent.id, "project_id": agent.project_id, "name": agent.name, "version": agent.current_version,
            "config": config, "created_at": agent.created_at, "updated_at": agent.updated_at}


@router.post("/agents", status_code=201)
async def create_agent(body: AgentCreate, state: State, principal: Admin) -> dict[str, Any]:
    _check_agent_config(state, body.config)
    async with state.db.session() as s:
        try:
            agent = await repo.create_agent(s, principal.organization_id, body.project_id, body.name, body.config.model_dump(mode="json"))
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "agent.created", agent.id, project_id=body.project_id)
        await s.refresh(agent)
        return await _agent_out(s, principal.organization_id, agent)


@router.get("/agents")
async def list_agents(state: State, principal: Auth, project_id: str | None = None) -> list[dict[str, Any]]:
    async with state.db.session() as s:
        return [await _agent_out(s, principal.organization_id, a) for a in await repo.list_agents(s, principal.organization_id, project_id)]


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, state: State, principal: Auth) -> dict[str, Any]:
    async with state.db.session() as s:
        try:
            return await _agent_out(s, principal.organization_id, await repo.get_agent(s, principal.organization_id, agent_id))
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc


@router.patch("/agents/{agent_id}")
async def update_agent(agent_id: str, body: AgentPatch, state: State, principal: Admin) -> dict[str, Any]:
    if body.config is not None:
        _check_agent_config(state, body.config)
    async with state.db.session() as s:
        try:
            agent = await repo.update_agent(
                s, principal.organization_id, agent_id, body.name, body.config.model_dump(mode="json") if body.config else None
            )
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "agent.updated", agent.id,
                         detail={"version": agent.current_version}, project_id=agent.project_id)
        await s.refresh(agent)
        return await _agent_out(s, principal.organization_id, agent)


@router.get("/projects")
async def list_projects(state: State, principal: Auth) -> list[dict[str, Any]]:
    async with state.db.session() as s:
        return [
            {"project_id": p.id, "name": p.name, "retention_days": p.retention_days, "created_at": p.created_at}
            for p in await repo.list_projects(s, principal.organization_id)
        ]


# --------------------------------------------------------------------------- providers / model registry


class ProviderRegister(BaseModel):
    """Register a *locally hosted* model. Hosted adapters are refused (spec §22.1)."""

    model_config = ConfigDict(extra="forbid")
    record: ModelRecord


@router.get("/providers")
async def list_providers(state: State, principal: Auth, health: bool = False) -> dict[str, Any]:
    """Model registry with capabilities, licences and which models the active profile uses.
    Never returns secrets: local model servers have none, and endpoints are internal names."""
    models = state.gateway.describe()
    out: dict[str, Any] = {
        "profile": state.gateway.profile_name,
        "deployment": state.config.deployment.model_dump(),
        "modes": {
            mode.value: {"available": not state.gateway.missing_for_mode(mode), "missing": state.gateway.missing_for_mode(mode),
                         "requires": list(MODE_REQUIREMENTS[mode])}
            for mode in SessionMode
        },
        "models": models,
    }
    if health:
        out["health"] = [h.model_dump(mode="json") for h in await state.gateway.health()]
    return out


@router.get("/providers/health")
async def providers_health(state: State, principal: Auth) -> dict[str, Any]:
    return {"profile": state.gateway.profile_name, "health": [h.model_dump(mode="json") for h in await state.gateway.health()]}


@router.post("/providers", status_code=201)
async def register_provider(body: ProviderRegister, state: State, principal: Admin) -> dict[str, Any]:
    record = body.record
    if record.adapter.startswith("hosted:"):
        raise ApiError(422, "hosted_provider_disabled", "hosted inference providers cannot be registered while external_model_apis is false",
                       "Register a locally hosted model, or enable external model APIs explicitly in platform.yaml.")
    if record.commercial_use_reviewed:
        raise ApiError(422, "review_flag_not_settable", "commercial_use_reviewed cannot be set through the API",
                       "It records a human licence review and is changed in models/registry.yaml only.")
    from duplex_adapters import ADAPTERS

    if record.adapter not in ADAPTERS:
        raise ApiError(422, "adapter_not_implemented", f"adapter '{record.adapter}' is not implemented", f"Available: {', '.join(sorted(ADAPTERS))}")
    if record.endpoint_key:
        ep = state.config.inference.get(record.endpoint_key)
        try:
            state.config.check_endpoint(record.endpoint_key, ep.endpoint if ep else None)
        except ConfigurationError as exc:
            raise ApiError(422, exc.code, exc.message, exc.hint) from exc
    async with state.db.session() as s:
        row = _registry_row(record)
        stmt = pg_insert(m.ModelRegistryEntry).values(**row)
        await s.execute(stmt.on_conflict_do_update(index_elements=[m.ModelRegistryEntry.model_id], set_={k: v for k, v in row.items() if k != "model_id"}))
        await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "provider.registered", record.model_id)
    state.gateway.records[record.model_id] = record
    return {"model_id": record.model_id, "registered": True, "active_as": None,
            "note": "Registered. A model becomes active when a profile in platform.yaml selects it."}


def _registry_row(record: ModelRecord) -> dict[str, Any]:
    return {
        "model_id": record.model_id, "capability": record.capability.value, "model_family": record.model_family,
        "checkpoint": record.checkpoint, "source_repo": record.source_repo, "model_revision": record.model_revision,
        "weights_path": record.weights_path, "runtime": record.runtime, "runtime_version": record.runtime_version,
        "quantization": record.quantization, "license_code": record.license_code, "license_weights": record.license_weights,
        "license_url": record.license_url, "commercial_use_reviewed": record.commercial_use_reviewed,
        "streaming_mode": record.streaming_mode, "adapter": record.adapter, "is_mock": record.is_mock, "enabled": record.enabled,
        "evaluation_score": record.evaluation_score, "last_evaluated_at": record.last_evaluated_at,
        "record": record.model_dump(mode="json"),
    }


# --------------------------------------------------------------------------- tools / actions / audit


class ToolRegister(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$", max_length=120)
    description: str = Field(default="", max_length=1000)
    input_schema: dict[str, Any]
    side_effect: bool = False
    requires_approval: bool = False
    timeout_ms: int = Field(default=15_000, ge=100, le=120_000)
    max_retries: int = Field(default=0, ge=0, le=3)
    enabled: bool = True
    kind: Literal["internal", "mcp"] = "internal"


@router.post("/tools", status_code=201)
async def register_tool(body: ToolRegister, state: State, principal: Admin) -> dict[str, Any]:
    """Register or update a tool definition: its schema and its policy (approval, timeout, retries).

    The handler is code or an MCP server configured by the operator. A definition
    with no handler is stored but can never run, and a side-effect tool always
    requires approval."""
    try:
        jsonschema.Draft202012Validator.check_schema(body.input_schema)
    except jsonschema.SchemaError as exc:
        raise ApiError(422, "invalid_schema", f"input_schema is not valid JSON Schema: {exc.message}") from exc
    requires_approval = body.requires_approval or body.side_effect
    async with state.db.session() as s:
        try:
            row = await repo.upsert_tool(
                s, principal.organization_id, body.project_id, body.name, description=body.description, kind=body.kind,
                input_schema=body.input_schema, side_effect=body.side_effect, requires_approval=requires_approval,
                timeout_ms=body.timeout_ms, max_retries=body.max_retries, enabled=body.enabled,
            )
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        await repo.audit(s, principal.organization_id, f"api_key:{principal.key_id}", "tool.registered", body.name, project_id=body.project_id)
        return {"tool_id": row.id, "name": row.name, "requires_approval": row.requires_approval, "enabled": row.enabled}


@router.get("/tools")
async def list_tools(state: State, principal: Auth, project_id: str) -> dict[str, Any]:
    async with state.db.session() as s:
        try:
            await repo.get_project(s, principal.organization_id, project_id)
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        tools = await repo.list_tools(s, principal.organization_id, project_id)
        servers = await repo.list_mcp_servers(s, principal.organization_id, project_id)
    return {
        "tools": [
            {"tool_id": t.id, "name": t.name, "description": t.description, "kind": t.kind, "input_schema": t.input_schema,
             "side_effect": t.side_effect, "requires_approval": t.requires_approval, "timeout_ms": t.timeout_ms,
             "max_retries": t.max_retries, "enabled": t.enabled, "mcp_server_id": t.mcp_server_id}
            for t in tools
        ],
        "mcp_servers": [
            {"server_id": x.id, "name": x.name, "transport": x.transport, "command": x.command, "url": x.url,
             "secret_ref": x.secret_ref, "tool_allowlist": x.tool_allowlist, "enabled": x.enabled, "healthy": x.healthy,
             "last_checked_at": x.last_checked_at}
            for x in servers
        ],
    }


@router.get("/tool-executions")
async def tool_executions(state: State, principal: Auth, project_id: str | None = None, session_id: str | None = None,
                          limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    async with state.db.session() as s:
        rows = await repo.list_tool_executions(s, principal.organization_id, project_id, session_id, limit)
    return [
        {"tool_execution_id": r.id, "tool_name": r.tool_name, "session_id": r.session_id, "task_id": r.task_id, "status": r.status,
         "approval_status": r.approval_status, "arguments": r.arguments, "result_summary": r.result_summary, "error": r.error,
         "duration_ms": r.duration_ms, "created_at": r.created_at, "completed_at": r.completed_at}
        for r in rows
    ]


@router.get("/actions")
async def list_actions(state: State, principal: Auth, project_id: str) -> list[dict[str, Any]]:
    """The project's action schema: what an agent may ask the application to do."""
    async with state.db.session() as s:
        rows = await repo.list_actions(s, principal.organization_id, project_id)
    if rows:
        return [
            {"name": r.name, "description": r.description, "kind": r.kind, "payload_schema": r.payload_schema,
             "requires_confirmation": r.requires_confirmation, "allowed_roles": r.allowed_roles, "enabled": r.enabled, "source": "project"}
            for r in rows
        ]
    return [
        {"name": a.name, "description": a.description, "kind": a.kind, "payload_schema": a.payload_schema,
         "requires_confirmation": a.requires_confirmation, "allowed_roles": list(a.allowed_roles), "enabled": True, "source": "platform_default"}
        for a in DEFAULT_ACTIONS
    ]


@router.get("/audit")
async def audit_log(state: State, principal: Admin, project_id: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    async with state.db.session() as s:
        rows = await repo.list_audit(s, principal.organization_id, project_id, limit)
    return [
        {"id": r.id, "actor": r.actor, "action": r.action, "target": r.target, "outcome": r.outcome, "detail": r.detail, "created_at": r.created_at}
        for r in rows
    ]


def new_id(prefix: str) -> str:
    return ids.new_id(prefix)
