#!/usr/bin/env python3
"""Seed the demo organisation and its example application data. Idempotent.

Runs inside the application image (``make seed``), where the database and the
embedding endpoint are reachable. It creates:

* the model registry rows (synced from ``models/registry.yaml``);
* an organisation, project, API key and agents;
* the project's action schema, tool definitions and one local MCP server;
* demo revenue rows and the demo report corpus, embedded with the *active*
  profile's embedding model.

A second organisation is created too, so tenant isolation can be tested.

API keys are shown once, on the last line, as JSON for ``scripts/apply_seed.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from duplex_contracts.actions import DEFAULT_ACTIONS
from duplex_core import ids
from duplex_core.config import REPO_ROOT, get_platform_config
from duplex_core.db import get_database, repo
from duplex_core.db import models as m
from duplex_core.security import generate_api_key
from duplex_models import ModelGateway
from duplex_reasoning.rag import ingest_documents, load_corpus
from duplex_tools.builtin import DEMO_REVENUE, build_builtin_tools
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

DEMO_ORG = "Halden Systems (demo)"
OTHER_ORG = "Other Organisation (isolation test)"

AGENT_CONFIG: dict[str, Any] = {
    "persona": (
        "You are Duplex, the voice assistant inside the Halden Systems analyst workspace. "
        "The workspace shows quarterly revenue by customer segment and a library of company reports. "
        "You help an analyst understand the numbers, find things in the reports and schedule reviews."
    ),
    "default_mode": "hybrid",
    # Requesting native_v2v where no local speech-to-speech model is enabled falls back to hybrid.
    "fallback_mode": "hybrid",
    "features": {},
    "pages": {"dashboard": "/", "reports": "/reports", "listener": "/listener", "console": "/console/sessions"},
    "allowed_tools": ["reports.search", "reports.read", "analytics.revenue", "calendar.schedule_review", "mcp.glossary.define"],
    "background_agent": {"type": "builtin"},
    "language": "en",
    "greeting": None,
    "task_deadline_ms": None,
}


async def sync_registry(db, gateway: ModelGateway) -> int:
    from duplex_api.routes.catalog import _registry_row

    async with db.session() as s:
        for record in gateway.records.values():
            row = _registry_row(record)
            stmt = pg_insert(m.ModelRegistryEntry).values(**row)
            await s.execute(stmt.on_conflict_do_update(index_elements=[m.ModelRegistryEntry.model_id], set_={k: v for k, v in row.items() if k != "model_id"}))
    return len(gateway.records)


async def ensure_org(db, name: str, project_name: str, rotate: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    async with db.session() as s:
        org = (await s.execute(select(m.Organization).where(m.Organization.name == name))).scalar_one_or_none()
        if org is None:
            org = m.Organization(id=ids.org_id(), name=name)
            s.add(org)
            await s.flush()
        project = (await s.execute(select(m.Project).where(m.Project.organization_id == org.id, m.Project.name == project_name))).scalar_one_or_none()
        if project is None:
            project = m.Project(id=ids.project_id(), organization_id=org.id, name=project_name, retention_days=30)
            s.add(project)
            await s.flush()
        keys = (await s.execute(select(m.ApiKey).where(m.ApiKey.organization_id == org.id, m.ApiKey.revoked_at.is_(None)))).scalars().all()
        if rotate and keys:
            from duplex_contracts.envelope import utcnow

            await s.execute(update(m.ApiKey).where(m.ApiKey.organization_id == org.id, m.ApiKey.revoked_at.is_(None)).values(revoked_at=utcnow()))
            keys = []
        if not keys:
            generated = generate_api_key()
            s.add(m.ApiKey(id=ids.new_id("key"), organization_id=org.id, name="bootstrap", key_prefix=generated.prefix, key_hash=generated.key_hash, role="admin"))
            out["api_key"] = generated.plaintext
        out.update(organization_id=org.id, project_id=project.id)
    return out


async def ensure_agent(db, org_id: str, project_id: str, name: str, config: dict[str, Any]) -> str:
    async with db.session() as s:
        existing = next((a for a in await repo.list_agents(s, org_id, project_id) if a.name == name), None)
        if existing is None:
            return (await repo.create_agent(s, org_id, project_id, name, config)).id
        _, current = await repo.get_agent_config(s, org_id, existing.id)
        if current != config:
            await repo.update_agent(s, org_id, existing.id, None, config)
        return existing.id


async def seed_project(db, gateway: ModelGateway, org_id: str, project_id: str, with_data: bool) -> dict[str, Any]:
    async with db.session() as s:
        for spec in DEFAULT_ACTIONS:
            stmt = pg_insert(m.ActionDefinition).values(
                id=ids.new_id("actdef"), organization_id=org_id, project_id=project_id, name=spec.name, description=spec.description,
                kind=spec.kind, payload_schema=spec.payload_schema, requires_confirmation=spec.requires_confirmation,
                allowed_roles=list(spec.allowed_roles), enabled=True,
            )
            await s.execute(
                stmt.on_conflict_do_update(
                    constraint="action_definitions_project_id_name_key",
                    set_={"payload_schema": spec.payload_schema, "description": spec.description, "kind": spec.kind,
                          "requires_confirmation": spec.requires_confirmation, "allowed_roles": list(spec.allowed_roles)},
                )
            )
        # Handlers live in code; these rows are the project's policy for them.
        for name, spec in build_builtin_tools(None, None).items():
            await repo.upsert_tool(
                s, org_id, project_id, name, description=spec.description, kind="internal", input_schema=spec.input_schema,
                side_effect=spec.side_effect, requires_approval=spec.requires_approval, timeout_ms=spec.timeout_ms,
                max_retries=spec.max_retries, max_result_bytes=spec.max_result_bytes, enabled=True,
            )
    stats: dict[str, Any] = {}
    if not with_data:
        return stats
    async with db.session() as s:
        stmt = pg_insert(m.McpServer).values(
            id=ids.new_id("mcp"), organization_id=org_id, project_id=project_id, name="glossary", transport="stdio",
            command=["python", "/app/examples/mcp-server/server.py"], tool_allowlist=["define"], enabled=True,
        )
        await s.execute(stmt.on_conflict_do_nothing(constraint="mcp_servers_project_id_name_key"))
        await s.execute(delete(m.DemoRevenue).where(m.DemoRevenue.organization_id == org_id, m.DemoRevenue.project_id == project_id))
        for row in DEMO_REVENUE:
            s.add(m.DemoRevenue(id=ids.new_id("rev"), organization_id=org_id, project_id=project_id, **row))
    stats["ingest"] = await ingest_documents(db, gateway.provider("embeddings"), org_id, project_id, load_corpus(REPO_ROOT / "demo" / "corpus"))
    return stats


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rotate-keys", action="store_true", help="revoke existing bootstrap keys and issue new ones")
    args = ap.parse_args()

    get_platform_config()
    gateway = ModelGateway.load()
    db = get_database()
    print(f"profile: {gateway.profile_name}; embedding model: {gateway.profile.get('embeddings')}", file=sys.stderr)
    models = await sync_registry(db, gateway)

    demo = await ensure_org(db, DEMO_ORG, "Analyst workspace", args.rotate_keys)
    demo["agent_id"] = await ensure_agent(db, demo["organization_id"], demo["project_id"], "Analyst copilot", AGENT_CONFIG)
    stats = await seed_project(db, gateway, demo["organization_id"], demo["project_id"], with_data=True)

    other = await ensure_org(db, OTHER_ORG, "Isolated project", args.rotate_keys)
    other["agent_id"] = await ensure_agent(
        db, other["organization_id"], other["project_id"], "Other agent", {**AGENT_CONFIG, "allowed_tools": ["reports.search"]}
    )
    await seed_project(db, gateway, other["organization_id"], other["project_id"], with_data=False)

    await gateway.close()
    await db.dispose()
    print(f"registry: {models} models synced; ingest: {stats.get('ingest')}", file=sys.stderr)
    print("DUPLEX_SEED_RESULT=" + json.dumps({"profile": gateway.profile_name, "demo": demo, "other": other}))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
