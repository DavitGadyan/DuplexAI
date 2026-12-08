"""Simulation and turn-level evaluation (spec §17.3 layers 1 and 2).

A scenario is a scripted conversation driven through a *real* session with a
virtual client: the same session code, model adapters, bus and Reasoning Agent
as a browser session, minus the microphone. For each turn the runner records
latency and checks labelled expectations (route, delegation, task outcome,
structured-result validity, citations).

Expectations in ``models/evaluation/dialogue/scenarios.yaml`` are human-written
labels. Rubric-based LLM judging is deliberately not included: it needs
calibration against human review first (spec §17.3).
"""

from __future__ import annotations

import asyncio
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from duplex_contracts.envelope import EventEnvelope, utcnow
from duplex_contracts.session import SessionCreateRequest, SessionMode
from duplex_contracts.ws import TextInput
from duplex_core import ids
from duplex_core.config import REPO_ROOT
from duplex_core.db import models as m
from duplex_core.logging import get_logger
from duplex_core.security import verify_session_token
from duplex_sessions.service import Principal
from sqlalchemy import update

log = get_logger("evaluation")

SCENARIOS_PATH = REPO_ROOT / "models" / "evaluation" / "dialogue" / "scenarios.yaml"


@dataclass
class VirtualClient:
    """Transport that records what a client would receive."""

    events: list[EventEnvelope] = field(default_factory=list)
    audio_frames: int = 0
    _cond: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def send_event(self, envelope: EventEnvelope) -> None:
        async with self._cond:
            self.events.append(envelope)
            self._cond.notify_all()

    async def send_audio(self, frame: bytes) -> None:
        self.audio_frames += 1

    async def close(self, code: int, reason: str) -> None:
        return None

    async def wait(self, predicate, timeout: float) -> EventEnvelope | None:
        deadline = time.monotonic() + timeout
        seen = 0
        async with self._cond:
            while True:
                for e in self.events[seen:]:
                    if predicate(e):
                        return e
                seen = len(self.events)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                try:
                    await asyncio.wait_for(self._cond.wait(), remaining)
                except TimeoutError:
                    return None


def load_scenarios(path: Path | None = None) -> list[dict[str, Any]]:
    return (yaml.safe_load((path or SCENARIOS_PATH).read_text()) or {}).get("scenarios", [])


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


async def run_scenario(state, principal: Principal, project_id: str, agent_id: str, scenario: dict[str, Any]) -> dict[str, Any]:
    created = await state.sessions.create(
        principal,
        SessionCreateRequest(project_id=project_id, agent_id=agent_id, mode=SessionMode(scenario.get("mode", "hybrid")),
                             context={"page": "/", "user_role": "analyst", "evaluation": True}),
    )
    claims = verify_session_token(state.settings.duplex_jwt_secret, created.client_token)
    session = await state.registry.get_or_create(claims)
    client = VirtualClient()
    await session.attach(client)
    turns: list[dict[str, Any]] = []
    try:
        for turn in scenario["turns"]:
            expect = turn.get("expect", {})
            mark = session.events.sequence
            started = time.perf_counter()
            await session.on_message(TextInput(type="text.input", text=turn["say"]))
            # Judge this turn by its own reply. A background result can be spoken between
            # turns, so "the next completed response" is not necessarily the reply to this turn.
            timeout = float(turn.get("timeout_s", 60))
            begun = await client.wait(
                lambda e, mark=mark: e.event_type == "agent.response.started" and e.sequence > mark and e.payload.get("reason") in ("user_turn", "system"),
                timeout,
            )
            done = begun and await client.wait(
                lambda e, rid=begun.payload["response_id"]: e.event_type == "agent.response.completed" and e.payload["response_id"] == rid, timeout
            )
            record: dict[str, Any] = {"say": turn["say"], "checks": {}, "metrics": {}}
            if done is None:
                record["checks"]["responded"] = False
                turns.append(record)
                continue
            payload = done.payload
            record["route"] = payload.get("route")
            record["reply"] = payload.get("text", "")
            record["metrics"] = {
                "response_ms": int((time.perf_counter() - started) * 1000),
                "llm_first_token_ms": payload["metrics"].get("llm_first_token_ms"),
                "time_to_first_audio_ms": payload["metrics"].get("time_to_first_audio_ms"),
            }
            checks = record["checks"]
            checks["responded"] = payload.get("status") == "completed" and bool(payload.get("text"))
            if "route" in expect:
                checks["route"] = payload.get("route") == expect["route"]
            if "route_in" in expect:
                checks["route"] = payload.get("route") in expect["route_in"]
            if "reply_contains" in expect:
                checks["reply_contains"] = all(s.lower() in payload.get("text", "").lower() for s in expect["reply_contains"])
            if expect.get("task"):
                want = expect["task"]
                terminal = await client.wait(
                    lambda e, mark=mark: e.event_type in ("task.completed", "task.failed", "task.cancelled") and e.sequence > mark,
                    float(turn.get("task_timeout_s", 180)),
                )
                status = terminal.event_type.split(".")[1] if terminal else "timeout"
                checks["task_status"] = status == want.get("status", "completed")
                if terminal is not None and terminal.event_type == "task.completed":
                    result = terminal.payload["result"]
                    record["metrics"]["task_ms"] = terminal.payload.get("duration_ms")
                    record["task_answer"] = result.get("answer", "")[:400]
                    checks["structured_result_valid"] = bool(result.get("answer")) and isinstance(result.get("key_findings"), list)
                    if "min_citations" in want:
                        checks["citations"] = len(result.get("citations", [])) >= int(want["min_citations"])
                    if "cites_any" in want:
                        cited = {c["source_id"] for c in result.get("citations", [])}
                        checks["cites_expected_source"] = bool(cited & set(want["cites_any"]))
                    if "answer_contains" in want:
                        checks["answer_contains"] = all(s.lower() in result.get("answer", "").lower() for s in want["answer_contains"])
                    # Let the spoken summary of this result finish before the next turn.
                    summary = await client.wait(
                        lambda e, seq=terminal.sequence: e.event_type == "agent.response.started" and e.sequence > seq and e.payload.get("reason") == "task_result",
                        60,
                    )
                    if summary is not None:
                        await client.wait(
                            lambda e, rid=summary.payload["response_id"]: e.event_type == "agent.response.completed" and e.payload["response_id"] == rid, 120
                        )
            if "actions" in expect:
                names = {e.payload["action"]["name"] for e in client.events if e.event_type == "agent.action" and e.sequence > mark}
                checks["actions"] = set(expect["actions"]) <= names
            turns.append(record)
    finally:
        await session.end("evaluation_finished")
    all_checks = [v for t in turns for v in t["checks"].values()]
    return {
        "scenario": scenario["name"], "session_id": created.session_id, "turns": turns,
        "passed": bool(all_checks) and all(all_checks), "checks_passed": sum(all_checks), "checks_total": len(all_checks),
    }


async def run_evaluation(state, principal: Principal, evaluation_id: str, project_id: str, agent_id: str, scenario_names: list[str] | None) -> None:
    scenarios = [s for s in load_scenarios() if not scenario_names or s["name"] in scenario_names]
    await _set(state, evaluation_id, status="running")
    results: list[dict[str, Any]] = []
    try:
        for scenario in scenarios:
            try:
                result = await run_scenario(state, principal, project_id, agent_id, scenario)
            except Exception as exc:  # noqa: BLE001 - one broken scenario must not hide the others
                log.exception("scenario_failed", scenario=scenario.get("name"))
                result = {"scenario": scenario.get("name", "?"), "turns": [], "passed": False, "checks_passed": 0, "checks_total": 1,
                          "error": f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:300]}
            results.append(result)
            async with state.db.session() as s:
                s.add(
                    m.EvaluationResult(
                        id=ids.new_id("evalres"), organization_id=principal.organization_id, evaluation_id=evaluation_id,
                        scenario=result["scenario"], dimension="simulation", passed=result["passed"], metrics=result,
                    )
                )
        response_ms = [t["metrics"]["response_ms"] for r in results for t in r["turns"] if t["metrics"].get("response_ms") is not None]
        task_ms = [t["metrics"]["task_ms"] for r in results for t in r["turns"] if t["metrics"].get("task_ms")]
        route_checks = [t["checks"]["route"] for r in results for t in r["turns"] if "route" in t["checks"]]
        task_checks = [t["checks"]["task_status"] for r in results for t in r["turns"] if "task_status" in t["checks"]]
        valid = [t["checks"]["structured_result_valid"] for r in results for t in r["turns"] if "structured_result_valid" in t["checks"]]
        summary = {
            "profile": state.gateway.profile_name,
            "models": {k: v for k, v in state.gateway.profile.items() if not k.endswith("_fallback")},
            "uses_mock_models": any(state.gateway.records[mid].is_mock for mid in state.gateway.profile.values()),
            "scenarios": len(results),
            "scenarios_passed": sum(r["passed"] for r in results),
            "checks_passed": sum(r["checks_passed"] for r in results),
            "checks_total": sum(r["checks_total"] for r in results),
            "delegation_accuracy": round(sum(route_checks) / len(route_checks), 3) if route_checks else None,
            "task_completion_rate": round(sum(task_checks) / len(task_checks), 3) if task_checks else None,
            "structured_output_validity": round(sum(valid) / len(valid), 3) if valid else None,
            "response_ms": {"p50": percentile(response_ms, 50), "p95": percentile(response_ms, 95), "p99": percentile(response_ms, 99),
                            "mean": round(statistics.fmean(response_ms), 1) if response_ms else None, "n": len(response_ms)},
            "task_ms": {"p50": percentile(task_ms, 50), "p95": percentile(task_ms, 95), "n": len(task_ms)},
            "label_source": "human-written expectations in models/evaluation/dialogue/scenarios.yaml",
        }
        await _set(state, evaluation_id, status="completed", summary=summary, completed_at=utcnow())
    except Exception as exc:  # noqa: BLE001
        log.exception("evaluation_failed", evaluation_id=evaluation_id)
        await _set(state, evaluation_id, status="failed", summary={"error": f"{type(exc).__name__}: {exc}"[:300]}, completed_at=utcnow())


async def _set(state, evaluation_id: str, **fields: Any) -> None:
    async with state.db.session() as s:
        await s.execute(update(m.Evaluation).where(m.Evaluation.id == evaluation_id).values(**fields))
