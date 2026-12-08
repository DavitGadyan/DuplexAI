"""Reasoning Agent process entry point.

    python -m duplex_reasoning.main

Separate process, separate model, separate budget from the Voice Agent
(spec §22.2). Talks to the rest of the platform only through the event bus,
the Tool Gateway's audit tables and the retrieval index.
"""

from __future__ import annotations

import asyncio
import signal
import time
from typing import Any

from duplex_core.bus import NatsBus
from duplex_core.config import get_platform_config, get_settings
from duplex_core.db import get_database
from duplex_core.db import models as m
from duplex_core.kv import RedisKV
from duplex_core.logging import configure_logging, get_logger
from duplex_core.telemetry import configure_tracing
from duplex_models import ModelGateway, VoicePriority
from duplex_tools.builtin import PgDemoData, build_builtin_tools
from duplex_tools.gateway import PgToolAuditStore, ToolContext, ToolGateway
from duplex_tools.mcp import McpManager, McpServerConfig
from prometheus_client import start_http_server
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .graph import ReasoningDeps
from .rag import PgRetriever
from .worker import ReasoningWorker

log = get_logger("reasoning-main")
POLICY_TTL_S = 15


class ProjectToolPolicy:
    """Reads which tools a project has enabled (``tool_definitions``), cached briefly."""

    def __init__(self, db):
        self._db = db
        self._cache: dict[tuple[str, str], tuple[float, dict[str, dict[str, Any]]]] = {}

    async def __call__(self, ctx: ToolContext) -> dict[str, dict[str, Any]]:
        key = (ctx.organization_id, ctx.project_id)
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < POLICY_TTL_S:
            return cached[1]
        from duplex_core.db import repo

        async with self._db.session() as s:
            rows = await repo.list_tools(s, ctx.organization_id, ctx.project_id)
        policy = {r.name: {"enabled": r.enabled, "requires_approval": r.requires_approval} for r in rows}
        self._cache[key] = (time.monotonic(), policy)
        return policy


async def load_mcp(db, manager: McpManager) -> dict:
    """Connect to operator-configured MCP servers and sync discovered tools into the project registry."""
    async with db.session() as s:
        servers = (await s.execute(select(m.McpServer).where(m.McpServer.enabled.is_(True)))).scalars().all()
        configs = [
            McpServerConfig(
                server_id=x.id, organization_id=x.organization_id, project_id=x.project_id, name=x.name, transport=x.transport,
                command=list(x.command or []), url=x.url, secret_ref=x.secret_ref, tool_allowlist=list(x.tool_allowlist or []),
            )
            for x in servers
        ]
    specs = await manager.connect(configs)
    health = manager.health()
    from duplex_core import ids

    async with db.session() as s:
        for config in configs:
            state = health.get(config.server_id, {})
            await s.execute(
                update(m.McpServer).where(m.McpServer.id == config.server_id).values(healthy=bool(state.get("healthy")), last_checked_at=_now())
            )
            for name, spec in specs.items():
                if not name.startswith(f"mcp.{config.name}."):
                    continue
                # Discovered tools appear in the project's registry. They start enabled because the
                # operator allowlisted them on the server row; the project can disable them there.
                stmt = pg_insert(m.ToolDefinition).values(
                    id=ids.new_id("tool"), organization_id=config.organization_id, project_id=config.project_id, name=name,
                    description=spec.description, kind="mcp", input_schema=spec.input_schema, side_effect=spec.side_effect,
                    requires_approval=spec.requires_approval, timeout_ms=spec.timeout_ms, mcp_server_id=config.server_id, enabled=True,
                )
                await s.execute(
                    stmt.on_conflict_do_update(
                        constraint="tool_definitions_project_id_name_key",
                        set_={"description": spec.description, "input_schema": spec.input_schema, "mcp_server_id": config.server_id},
                    )
                )
    return specs


def _now():
    from duplex_contracts.envelope import utcnow

    return utcnow()


async def main() -> None:
    settings = get_settings()
    configure_logging("reasoning-agent", settings.duplex_log_level, settings.duplex_log_transcripts)
    config = get_platform_config()
    configure_tracing("duplex-reasoning-agent", settings.otel_exporter_otlp_endpoint, config.deployment.external_telemetry)
    gateway = ModelGateway.load()
    db = get_database()
    kv = RedisKV(settings.redis_url)
    bus = NatsBus(settings.nats_url, max_deliver=config.tasks.max_deliver)
    await bus.connect()

    retriever = PgRetriever(db, gateway.provider("embeddings"), gateway.provider("reranker"))
    specs = build_builtin_tools(retriever, PgDemoData(db))
    mcp = McpManager(config)
    try:
        specs.update(await load_mcp(db, mcp))
    except Exception:  # noqa: BLE001 - MCP is optional; the agent still works without it
        log.exception("mcp_load_failed")
    tools = ToolGateway(
        specs, PgToolAuditStore(db), kv, approval_timeout_ms=config.tasks.approval_timeout_ms, policy=ProjectToolPolicy(db)
    )
    deps = ReasoningDeps(
        llm=gateway.provider("reasoning_llm"), tools=tools, priority=VoicePriority(kv), profile=gateway.profile_name, tuning=config.reasoning
    )
    worker = ReasoningWorker(bus=bus, kv=kv, deps=deps, config=config)
    await worker.start()
    start_http_server(9101)  # Prometheus metrics, internal network only
    log.info("reasoning_agent_ready", profile=gateway.profile_name, model=gateway.profile.get("reasoning_llm"), tools=sorted(specs))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    log.info("reasoning_agent_stopping")
    await worker.stop()
    await mcp.close()
    await gateway.close()
    await bus.close()
    await kv.close()
    await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
