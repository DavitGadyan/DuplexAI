"""Evaluation endpoints (spec §13.1, §17.3)."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from duplex_core.db import repo
from duplex_sessions.service import ApiError
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict

from ..deps import Auth, State
from ..evaluation import load_scenarios, run_evaluation

router = APIRouter(prefix="/v1", tags=["evaluations"])


class EvaluationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    agent_id: str
    kind: Literal["simulation"] = "simulation"
    scenarios: list[str] | None = None


def _view(row, results=None) -> dict[str, Any]:
    out = {"evaluation_id": row.id, "project_id": row.project_id, "kind": row.kind, "status": row.status, "config": row.config,
           "summary": row.summary, "session_id": row.session_id, "created_at": row.created_at, "completed_at": row.completed_at}
    if results is not None:
        out["results"] = [
            {"scenario": r.scenario, "dimension": r.dimension, "passed": r.passed, "metrics": r.metrics, "created_at": r.created_at}
            for r in results
        ]
    return out


@router.get("/evaluations/scenarios")
async def scenarios(principal: Auth) -> list[dict[str, Any]]:
    return [{"name": s["name"], "mode": s.get("mode", "hybrid"), "turns": len(s["turns"])} for s in load_scenarios()]


@router.post("/evaluations", status_code=202)
async def start_evaluation(body: EvaluationCreate, state: State, principal: Auth, request: Request) -> dict[str, Any]:
    known = {s["name"] for s in load_scenarios()}
    if body.scenarios and (unknown := set(body.scenarios) - known):
        raise ApiError(422, "unknown_scenario", f"unknown scenarios: {', '.join(sorted(unknown))}", f"Available: {', '.join(sorted(known))}")
    async with state.db.session() as s:
        try:
            agent = await repo.get_agent(s, principal.organization_id, body.agent_id)
            row = await repo.create_evaluation(
                s, principal.organization_id, body.project_id, body.kind, {"agent_id": body.agent_id, "scenarios": body.scenarios}
            )
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        if agent.project_id != body.project_id:
            raise ApiError(404, "not_found", f"agent '{body.agent_id}' not found")
        view = _view(row)
    task = asyncio.create_task(run_evaluation(state, principal, row.id, body.project_id, body.agent_id, body.scenarios))
    # Keep a reference so the run is not garbage-collected mid-flight.
    request.app.state.background.add(task)
    task.add_done_callback(request.app.state.background.discard)
    return view


@router.get("/evaluations")
async def list_evaluations(state: State, principal: Auth, project_id: str | None = None, limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    async with state.db.session() as s:
        return [_view(r) for r in await repo.list_evaluations(s, principal.organization_id, project_id, limit)]


@router.get("/evaluations/{evaluation_id}")
async def get_evaluation(evaluation_id: str, state: State, principal: Auth) -> dict[str, Any]:
    async with state.db.session() as s:
        try:
            row = await repo.get_evaluation(s, principal.organization_id, evaluation_id)
        except repo.NotFound as exc:
            raise ApiError(404, "not_found", str(exc)) from exc
        return _view(row, await repo.list_evaluation_results(s, principal.organization_id, evaluation_id))
