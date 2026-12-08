"""Data for the example analyst application (``apps/web``).

This is application data, not platform API: a real integrator's own backend
would serve it. It lives here so the demo runs from one compose file.
"""

from __future__ import annotations

from typing import Any

from duplex_core.db import models as m
from duplex_core.db import repo
from duplex_core.db.repo import scoped
from duplex_sessions.service import ApiError
from duplex_tools.builtin import summarize_revenue
from fastapi import APIRouter

from ..deps import Auth, State

router = APIRouter(prefix="/v1/demo", tags=["demo"])


async def _project(state, principal, project_id: str) -> None:
    async with state.db.session() as s:
        try:
            await repo.get_project(s, principal.organization_id, project_id)
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc


@router.get("/revenue")
async def revenue(project_id: str, state: State, principal: Auth) -> dict[str, Any]:
    await _project(state, principal, project_id)
    async with state.db.session() as s:
        rows = (
            await s.execute(scoped(m.DemoRevenue, principal.organization_id).where(m.DemoRevenue.project_id == project_id).order_by(m.DemoRevenue.quarter))
        ).scalars().all()
    data = [
        {"quarter": r.quarter, "segment": r.segment, "revenue_usd_k": r.revenue_usd_k, "customers": r.customers,
         "renewal_rate": r.renewal_rate, "churned_arr_usd_k": r.churned_arr_usd_k}
        for r in rows
    ]
    return {"rows": data, "summary": summarize_revenue(data, None) if data else None}


@router.get("/reports")
async def reports(project_id: str, state: State, principal: Auth) -> list[dict[str, Any]]:
    await _project(state, principal, project_id)
    async with state.db.session() as s:
        index = (
            await s.execute(
                scoped(m.RagIndex, principal.organization_id).where(m.RagIndex.project_id == project_id).order_by(m.RagIndex.version.desc())
            )
        ).scalars().first()
        if index is None:
            return []
        docs = (
            await s.execute(scoped(m.RagDocument, principal.organization_id).where(m.RagDocument.index_id == index.id).order_by(m.RagDocument.source_id))
        ).scalars().all()
    index_info = {"embedding_model": index.embedding_model_id, "index_version": index.version, "dimension": index.dimension, "metric": index.metric}
    return [
        {"source_id": d.source_id, "title": d.title, "uri": d.uri, "chars": len(d.content), **_describe(d.content), "index": index_info}
        for d in docs
    ]


def _describe(content: str) -> dict[str, Any]:
    sections = [ln[3:].strip() for ln in content.splitlines() if ln.startswith("## ")]
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip() and not p.lstrip().startswith("#")]
    # The first paragraph of every demo document is the "fictional company" notice; the excerpt is the next one.
    excerpt = next((p for p in paragraphs if "fictional company" not in p), paragraphs[0] if paragraphs else "")
    return {"sections": sections, "excerpt": " ".join(excerpt.split())[:220], "words": len(content.split())}


@router.get("/reports/{source_id}")
async def report(source_id: str, project_id: str, state: State, principal: Auth) -> dict[str, Any]:
    await _project(state, principal, project_id)
    async with state.db.session() as s:
        doc = (
            await s.execute(
                scoped(m.RagDocument, principal.organization_id)
                .join(m.RagIndex, m.RagIndex.id == m.RagDocument.index_id)
                .where(m.RagDocument.project_id == project_id, m.RagDocument.source_id == source_id)
                .order_by(m.RagIndex.version.desc())
            )
        ).scalars().first()
    if doc is None:
        raise ApiError(404, "not_found", f"report '{source_id}' not found")
    return {"source_id": doc.source_id, "title": doc.title, "content": doc.content}


@router.get("/reviews")
async def reviews(project_id: str, state: State, principal: Auth) -> list[dict[str, Any]]:
    await _project(state, principal, project_id)
    async with state.db.session() as s:
        rows = (
            await s.execute(scoped(m.DemoReview, principal.organization_id).where(m.DemoReview.project_id == project_id).order_by(m.DemoReview.created_at.desc()))
        ).scalars().all()
    return [
        {"review_id": r.id, "title": r.title, "scheduled_for": r.scheduled_for, "attendees": r.attendees, "notes": r.notes,
         "created_by_task": r.created_by_task, "created_at": r.created_at}
        for r in rows
    ]
