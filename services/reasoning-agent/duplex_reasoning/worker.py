"""Reasoning worker: consumes task requests from the bus and runs Agent 2 (spec §22.2).

Per task it guarantees:

* **idempotency**: a redelivered request that already finished is acknowledged and skipped;
* **deadline**: work stops when ``deadline_ms`` (measured from request creation) expires;
* **cooperative cancellation**: a cancel message or flag stops the run at the next await;
* **retry**: a retryable local-provider failure is redelivered up to the bus's ``max_deliver``;
* **observability**: started / progress / tool / terminal events, all carrying the task version.

The worker has no access to session state. It sees only the task payload.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import Any

import httpx
from duplex_adapters import ProviderError
from duplex_agent_contracts import (
    ReasoningResult,
    TaskCancelRequest,
    TaskError,
    TaskEvent,
    TaskEventType,
    TaskKind,
    TaskRequest,
)
from duplex_contracts.envelope import utcnow
from duplex_contracts.providers import ConfigurationError
from duplex_core import ids
from duplex_core.bus import BusUnavailable, Subscription, TaskBus, TaskDelivery
from duplex_core.config import PlatformConfig
from duplex_core.kv import KV, cancel_key, idempotency_key, is_task_cancelled
from duplex_core.logging import get_logger
from duplex_core.telemetry import PROVIDER_ERRORS, TASK_DURATION, TASKS, span

from .graph import ReasoningDeps, StructuredOutputError, build_graph, run_listener_analysis

log = get_logger("reasoning-worker")


class ReasoningWorker:
    def __init__(self, *, bus: TaskBus, kv: KV, deps: ReasoningDeps, config: PlatformConfig):
        self._bus = bus
        self._kv = kv
        self._deps = deps
        self._config = config
        self._running: dict[tuple[str, int], asyncio.Task] = {}
        self._cancel_reasons: dict[tuple[str, int], str] = {}
        self._subs: list[Subscription] = []
        self.completed = 0

    async def start(self) -> None:
        self._subs.append(await self._bus.subscribe_cancels(self._on_cancel))
        self._subs.append(await self._bus.consume_tasks(self.handle, self._config.tasks.worker_concurrency))
        log.info("reasoning_worker_started", concurrency=self._config.tasks.worker_concurrency, model=self._deps.llm.record.model_id)

    async def stop(self) -> None:
        for sub in self._subs:
            await sub.stop()
        self._subs.clear()

    # ------------------------------------------------------------------ cancellation

    async def _on_cancel(self, request: TaskCancelRequest) -> None:
        for (task_id, version), run in list(self._running.items()):
            if task_id == request.task_id and request.task_version in (None, version) and not run.done():
                self._cancel_reasons[(task_id, version)] = request.reason
                run.cancel()

    # ------------------------------------------------------------------ one task

    async def handle(self, request: TaskRequest, delivery: TaskDelivery) -> None:
        key = (request.task_id, request.task_version)
        emit = self._emitter(request)

        if await is_task_cancelled(self._kv, request.task_id, request.task_version):
            reason = (
                await self._kv.get(cancel_key(request.task_id, request.task_version))
                or await self._kv.get(cancel_key(request.task_id))
                or "user_requested"
            )
            await emit(TaskEventType.CANCELLED, {"reason": reason})
            await delivery.ack()
            return

        idem = idempotency_key(request.idempotency_key)
        deadline_s = request.deadline_ms / 1000
        if not await self._kv.set(idem, "running", ttl_s=int(deadline_s) + 120, nx=True):
            state = await self._kv.get(idem)
            if state == "done" or delivery.attempt == 1:
                # Finished already, or a duplicate publish of work another delivery owns.
                log.info("task_duplicate_skipped", task_id=request.task_id, state=state)
                await delivery.ack()
                return
            # attempt > 1 with state "running": the previous attempt crashed. Take over.

        age_s = max((utcnow() - request.created_at).total_seconds(), 0)
        remaining = deadline_s - age_s
        await emit(TaskEventType.STARTED, {"attempt": delivery.attempt})
        if remaining <= 0:
            await self._fail(emit, request, TaskError(code="deadline_exceeded", message="deadline passed before the task started", retryable=True))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
            return

        started = time.monotonic()
        run = asyncio.create_task(self._run(request, emit), name=f"task-{request.task_id}-v{request.task_version}")
        self._running[key] = run
        heartbeat = asyncio.create_task(self._heartbeat(delivery))
        try:
            with span("reasoning.task", traceparent=request.trace_id, task_id=request.task_id, task_version=request.task_version, kind=request.kind.value):
                result = await asyncio.wait_for(run, remaining)
            await emit(TaskEventType.COMPLETED, {"result": result})
            await self._kv.set(idem, "done", ttl_s=3600)
            TASKS.labels(status="completed", kind=request.kind.value).inc()
            TASK_DURATION.labels(kind=request.kind.value).observe(time.monotonic() - started)
            self.completed += 1
            await delivery.ack()
        except TimeoutError:
            await self._fail(emit, request, TaskError(code="deadline_exceeded", message="the task did not finish before its deadline", retryable=True))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
        except asyncio.CancelledError:
            if key in self._cancel_reasons:
                # Cooperative cancellation requested for this task: confirm it and stop.
                await asyncio.shield(emit(TaskEventType.CANCELLED, {"reason": self._cancel_reasons.pop(key)}))
                await self._kv.set(idem, "done", ttl_s=3600)
                TASKS.labels(status="cancelled", kind=request.kind.value).inc()
                await delivery.ack()
                return
            # The worker itself is shutting down: give the task back for redelivery.
            run.cancel()
            await self._kv.delete(idem)
            await delivery.nak()
            raise
        except ProviderError as exc:
            PROVIDER_ERRORS.labels(capability=exc.capability).inc()
            if exc.retryable and delivery.attempt < self._config.tasks.max_deliver:
                log.warning("task_retry", task_id=request.task_id, attempt=delivery.attempt, error=exc.message)
                await emit(TaskEventType.PROGRESS, {"step": "retrying", "message": "A local model was unavailable; retrying", "percent": None})
                await self._kv.delete(idem)
                await delivery.nak(delay_s=min(2.0 * delivery.attempt, 10.0))
                return
            # Fail closed: no hosted fallback exists (spec §22.1).
            await self._fail(emit, request, TaskError(code=exc.code, message=exc.message, retryable=exc.retryable))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
        except ConfigurationError as exc:
            # For example an HTTP agent endpoint outside the deployment. Not retryable: the configuration is wrong.
            await self._fail(emit, request, TaskError(code=exc.code, message=exc.message, retryable=False))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
        except StructuredOutputError as exc:
            await self._fail(emit, request, TaskError(code="invalid_model_output", message=str(exc), retryable=True))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
        except Exception as exc:  # noqa: BLE001
            log.exception("task_failed", task_id=request.task_id)
            await self._fail(emit, request, TaskError(code="internal_error", message=f"{type(exc).__name__}: {exc}"[:300]))
            await self._kv.set(idem, "done", ttl_s=3600)
            await delivery.ack()
        finally:
            heartbeat.cancel()
            self._running.pop(key, None)
            self._cancel_reasons.pop(key, None)

    async def _heartbeat(self, delivery: TaskDelivery) -> None:
        while True:
            await asyncio.sleep(20)
            await delivery.in_progress()

    async def _fail(self, emit, request: TaskRequest, error: TaskError) -> None:
        TASKS.labels(status="failed", kind=request.kind.value).inc()
        await emit(TaskEventType.FAILED, {"error": error.model_dump()})

    def _emitter(self, request: TaskRequest):
        trace_id = request.trace_id.split("-")[1] if request.trace_id and request.trace_id.count("-") == 3 else None

        async def emit(event_type: TaskEventType, payload: dict[str, Any]) -> None:
            event = TaskEvent(
                event_id=ids.event_id(), type=event_type, task_id=request.task_id, task_version=request.task_version,
                session_id=request.session_id, correlation_id=request.correlation_id, trace_id=trace_id,
                timestamp=utcnow(), payload=payload,
            )
            for attempt in range(3):
                try:
                    await self._bus.publish_task_event(event)
                    return
                except BusUnavailable:
                    # Same event_id on every retry, so the bus dedupes if an earlier attempt did land.
                    await asyncio.sleep(0.3 * (attempt + 1))
            log.error("task_event_lost", task_id=request.task_id, type=event_type.value)

        return emit

    # ------------------------------------------------------------------ execution

    async def _run(self, request: TaskRequest, emit) -> dict[str, Any]:
        if request.kind == TaskKind.LISTENER_ANALYSIS:
            return await run_listener_analysis(self._deps, request, emit)
        if request.agent.type == "http":
            return await self._run_http_agent(request, emit)
        graph = build_graph(self._deps, emit)
        state = await graph.ainvoke({"request": request})
        return state["result"]

    async def _run_http_agent(self, request: TaskRequest, emit) -> dict[str, Any]:
        """Forward the task to an existing customer agent (spec §10.1 option 2).

        The endpoint must be an internal host or explicitly allowlisted. The
        agent answers with NDJSON lines: ``{"type":"progress",...}`` any number
        of times, then one ``{"type":"result","result":{...}}``.
        """
        endpoint = request.agent.endpoint
        if not endpoint:
            raise ProviderError("agent", "http agent has no endpoint configured", retryable=False, code="agent_misconfigured")
        self._config.check_endpoint("background_agent", endpoint)
        result: dict[str, Any] | None = None
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(request.deadline_ms / 1000, connect=3.0)) as client:
                async with client.stream("POST", endpoint, json=request.model_dump(mode="json")) as resp:
                    if resp.status_code >= 400:
                        raise ProviderError("agent", f"http agent returned {resp.status_code}", retryable=resp.status_code >= 500)
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            msg = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if msg.get("type") == "progress":
                            await emit(TaskEventType.PROGRESS, {
                                "step": str(msg.get("step", "working"))[:80], "message": str(msg.get("message", ""))[:300], "percent": msg.get("percent"),
                            })
                        elif msg.get("type") == "result":
                            result = msg.get("result")
                        elif msg.get("type") == "error":
                            raise ProviderError("agent", str(msg.get("message", "agent error"))[:300], retryable=False, code="agent_error")
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderError("agent", f"cannot reach http agent: {exc}", retryable=True, code="agent_unavailable") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("agent", f"http agent request failed: {exc}", retryable=True, code="agent_unavailable") from exc
        if result is None:
            raise StructuredOutputError("http agent finished without a result")
        with contextlib.suppress(Exception):
            return ReasoningResult.model_validate(result).model_dump(mode="json")
        raise StructuredOutputError("http agent result did not match the ReasoningResult schema")
