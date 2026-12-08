"""Event bus for the agent-to-agent task protocol (spec §7.3, §22.2).

Durable work travels on NATS JetStream:

* ``duplex.tasks.requested``            work queue consumed by reasoning workers (explicit ack)
* ``duplex.tasks.events.<session_id>``  progress / tool / result events, acked by the session
* ``duplex.tasks.cancel``               cancellation requests (core NATS; the durable flag lives in the KV)
* ``duplex.tools.approval``             approval decisions (core NATS; durable flag in the KV)

Publishing uses ``Nats-Msg-Id`` so a retried publish is deduplicated by the
server. Audio never touches the bus.

:class:`InMemoryBus` implements the same interface for unit tests.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Protocol

from duplex_agent_contracts import TaskCancelRequest, TaskEvent, TaskRequest, ToolApprovalDecision

from duplex_core.logging import get_logger

log = get_logger("bus")

STREAM_TASKS = "DUPLEX_TASKS"
STREAM_TASK_EVENTS = "DUPLEX_TASK_EVENTS"
SUBJECT_TASK_REQUESTED = "duplex.tasks.requested"
SUBJECT_TASK_EVENTS = "duplex.tasks.events"
SUBJECT_TASK_CANCEL = "duplex.tasks.cancel"
SUBJECT_TOOL_APPROVAL = "duplex.tools.approval"
WORKER_CONSUMER = "reasoning-workers"


class BusUnavailable(Exception):
    """The bus rejected or could not accept a durable message. Callers must surface this,
    never drop the task silently (spec §16.2)."""


TaskHandler = Callable[[TaskRequest, "TaskDelivery"], Awaitable[None]]
TaskEventHandler = Callable[[TaskEvent], Awaitable[None]]
CancelHandler = Callable[[TaskCancelRequest], Awaitable[None]]
ApprovalHandler = Callable[[ToolApprovalDecision], Awaitable[None]]


class TaskDelivery(Protocol):
    attempt: int

    async def ack(self) -> None: ...
    async def nak(self, delay_s: float = 1.0) -> None: ...
    async def in_progress(self) -> None: ...
    async def term(self) -> None: ...


class Subscription(Protocol):
    async def stop(self) -> None: ...


class TaskBus(Protocol):
    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def healthy(self) -> bool: ...
    async def publish_task(self, request: TaskRequest) -> None: ...
    async def publish_task_event(self, event: TaskEvent) -> None: ...
    async def publish_cancel(self, request: TaskCancelRequest) -> None: ...
    async def publish_approval(self, decision: ToolApprovalDecision) -> None: ...
    async def consume_tasks(self, handler: TaskHandler, concurrency: int) -> Subscription: ...
    async def subscribe_task_events(self, session_id: str, handler: TaskEventHandler) -> Subscription: ...
    async def subscribe_cancels(self, handler: CancelHandler) -> Subscription: ...
    async def subscribe_approvals(self, handler: ApprovalHandler) -> Subscription: ...


# --------------------------------------------------------------------------- NATS


class _NatsDelivery:
    def __init__(self, msg):
        self._msg = msg
        md = msg.metadata
        self.attempt = md.num_delivered if md else 1

    async def ack(self) -> None:
        with contextlib.suppress(Exception):
            await self._msg.ack()

    async def nak(self, delay_s: float = 1.0) -> None:
        with contextlib.suppress(Exception):
            await self._msg.nak(delay=delay_s)

    async def in_progress(self) -> None:
        with contextlib.suppress(Exception):
            await self._msg.in_progress()

    async def term(self) -> None:
        with contextlib.suppress(Exception):
            await self._msg.term()


class _TaskSub:
    def __init__(self, tasks: list[asyncio.Task], cleanup: Callable[[], Awaitable[None]] | None = None):
        self._tasks = tasks
        self._cleanup = cleanup

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        if self._cleanup:
            with contextlib.suppress(Exception):
                await self._cleanup()


class NatsBus:
    def __init__(self, url: str, *, max_deliver: int = 3, ack_wait_s: int = 120):
        self.url = url
        self.max_deliver = max_deliver
        self.ack_wait_s = ack_wait_s
        self._nc = None
        self._js = None

    async def connect(self) -> None:
        import nats
        from nats.js.api import RetentionPolicy, StorageType, StreamConfig

        self._nc = await nats.connect(
            self.url, max_reconnect_attempts=-1, reconnect_time_wait=1, name="duplex", connect_timeout=5
        )
        self._js = self._nc.jetstream()
        for cfg in (
            StreamConfig(
                name=STREAM_TASKS,
                subjects=[SUBJECT_TASK_REQUESTED],
                retention=RetentionPolicy.WORK_QUEUE,
                storage=StorageType.FILE,
                max_age=3600,
                duplicate_window=300,
            ),
            StreamConfig(
                name=STREAM_TASK_EVENTS,
                subjects=[f"{SUBJECT_TASK_EVENTS}.*"],
                retention=RetentionPolicy.LIMITS,
                storage=StorageType.FILE,
                max_age=3600,
                duplicate_window=300,
            ),
        ):
            try:
                await self._js.add_stream(cfg)
            except Exception:
                await self._js.update_stream(cfg)

    async def close(self) -> None:
        if self._nc:
            with contextlib.suppress(Exception):
                await self._nc.drain()
            self._nc = None

    async def healthy(self) -> bool:
        return bool(self._nc and self._nc.is_connected)

    async def _publish(self, subject: str, data: bytes, msg_id: str) -> None:
        if not self._js or not await self.healthy():
            raise BusUnavailable("event bus is not connected")
        try:
            await self._js.publish(subject, data, headers={"Nats-Msg-Id": msg_id}, timeout=3)
        except Exception as exc:  # noqa: BLE001 - any failure here must not lose the task silently
            raise BusUnavailable(f"publish to {subject} failed: {exc}") from exc

    async def publish_task(self, request: TaskRequest) -> None:
        await self._publish(SUBJECT_TASK_REQUESTED, request.model_dump_json().encode(), request.idempotency_key)

    async def publish_task_event(self, event: TaskEvent) -> None:
        await self._publish(
            f"{SUBJECT_TASK_EVENTS}.{event.session_id}", event.model_dump_json().encode(), event.event_id
        )

    async def publish_cancel(self, request: TaskCancelRequest) -> None:
        if not self._nc:
            raise BusUnavailable("event bus is not connected")
        await self._nc.publish(SUBJECT_TASK_CANCEL, request.model_dump_json().encode())

    async def publish_approval(self, decision: ToolApprovalDecision) -> None:
        if not self._nc:
            raise BusUnavailable("event bus is not connected")
        await self._nc.publish(SUBJECT_TOOL_APPROVAL, decision.model_dump_json().encode())

    async def consume_tasks(self, handler: TaskHandler, concurrency: int) -> Subscription:
        from nats.js.api import AckPolicy, ConsumerConfig

        psub = await self._js.pull_subscribe(
            SUBJECT_TASK_REQUESTED,
            durable=WORKER_CONSUMER,
            stream=STREAM_TASKS,
            config=ConsumerConfig(
                ack_policy=AckPolicy.EXPLICIT,
                max_deliver=self.max_deliver,
                ack_wait=self.ack_wait_s,
                max_ack_pending=max(concurrency * 2, 4),
            ),
        )
        sem = asyncio.Semaphore(concurrency)
        running: set[asyncio.Task] = set()

        async def run_one(msg) -> None:
            delivery = _NatsDelivery(msg)
            try:
                request = TaskRequest.model_validate_json(msg.data)
            except Exception:
                log.error("task_request_invalid", size=len(msg.data))
                await delivery.term()
                sem.release()
                return
            try:
                await handler(request, delivery)
            except asyncio.CancelledError:
                await delivery.nak()
                raise
            except Exception:
                log.exception("task_handler_crashed", task_id=request.task_id)
                await delivery.nak(delay_s=2)
            finally:
                sem.release()

        async def loop() -> None:
            while True:
                await sem.acquire()
                try:
                    msgs = await psub.fetch(1, timeout=2)
                except TimeoutError:
                    sem.release()
                    continue
                except asyncio.CancelledError:
                    sem.release()
                    raise
                except Exception:
                    sem.release()
                    await asyncio.sleep(1)
                    continue
                t = asyncio.create_task(run_one(msgs[0]))
                running.add(t)
                t.add_done_callback(running.discard)

        main = asyncio.create_task(loop())

        async def cleanup() -> None:
            for t in list(running):
                t.cancel()
            await asyncio.gather(*running, return_exceptions=True)

        return _TaskSub([main], cleanup)

    async def subscribe_task_events(self, session_id: str, handler: TaskEventHandler) -> Subscription:
        from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy

        psub = await self._js.pull_subscribe(
            f"{SUBJECT_TASK_EVENTS}.{session_id}",
            stream=STREAM_TASK_EVENTS,
            config=ConsumerConfig(
                ack_policy=AckPolicy.EXPLICIT,
                deliver_policy=DeliverPolicy.NEW,
                inactive_threshold=300,
                max_deliver=5,
                ack_wait=30,
            ),
        )

        async def loop() -> None:
            while True:
                try:
                    msgs = await psub.fetch(16, timeout=1)
                except TimeoutError:
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await asyncio.sleep(0.5)
                    continue
                for msg in msgs:
                    try:
                        event = TaskEvent.model_validate_json(msg.data)
                    except Exception:
                        await msg.term()
                        continue
                    try:
                        await handler(event)
                        await msg.ack()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception("task_event_handler_failed", task_id=event.task_id, type=event.type)
                        await msg.nak(delay=1)

        async def cleanup() -> None:
            await psub.unsubscribe()

        return _TaskSub([asyncio.create_task(loop())], cleanup)

    async def _core_sub(self, subject: str, parse, handler) -> Subscription:
        async def cb(msg) -> None:
            try:
                await handler(parse(msg.data))
            except Exception:
                log.exception("bus_handler_failed", subject=subject)

        sub = await self._nc.subscribe(subject, cb=cb)

        async def cleanup() -> None:
            await sub.unsubscribe()

        return _TaskSub([], cleanup)

    async def subscribe_cancels(self, handler: CancelHandler) -> Subscription:
        return await self._core_sub(SUBJECT_TASK_CANCEL, TaskCancelRequest.model_validate_json, handler)

    async def subscribe_approvals(self, handler: ApprovalHandler) -> Subscription:
        return await self._core_sub(SUBJECT_TOOL_APPROVAL, ToolApprovalDecision.model_validate_json, handler)


# --------------------------------------------------------------------------- in-memory (tests)


class _MemDelivery:
    def __init__(self, bus: InMemoryBus, request: TaskRequest, attempt: int):
        self._bus = bus
        self._request = request
        self.attempt = attempt
        self.acked = False

    async def ack(self) -> None:
        self.acked = True

    async def nak(self, delay_s: float = 1.0) -> None:
        if self.attempt < self._bus.max_deliver:
            await self._bus._queue.put((self._request, self.attempt + 1))

    async def in_progress(self) -> None:
        return None

    async def term(self) -> None:
        self.acked = True


class InMemoryBus:
    """Single-process stand-in with the same delivery semantics that matter to callers:
    publish dedupe by id, redelivery on nak, per-session event fan-out."""

    def __init__(self, max_deliver: int = 3):
        self.max_deliver = max_deliver
        self.available = True
        self._queue: asyncio.Queue[tuple[TaskRequest, int]] = asyncio.Queue()
        self._seen_ids: set[str] = set()
        self._event_handlers: dict[str, list[TaskEventHandler]] = defaultdict(list)
        self._cancel_handlers: list[CancelHandler] = []
        self._approval_handlers: list[ApprovalHandler] = []
        self.published_tasks: list[TaskRequest] = []
        self.published_events: list[TaskEvent] = []

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def healthy(self) -> bool:
        return self.available

    def _check(self) -> None:
        if not self.available:
            raise BusUnavailable("event bus is not connected")

    async def publish_task(self, request: TaskRequest) -> None:
        self._check()
        if request.idempotency_key in self._seen_ids:
            return
        self._seen_ids.add(request.idempotency_key)
        self.published_tasks.append(request)
        await self._queue.put((request, 1))

    async def publish_task_event(self, event: TaskEvent) -> None:
        self._check()
        if event.event_id in self._seen_ids:
            return
        self._seen_ids.add(event.event_id)
        self.published_events.append(event)
        for handler in list(self._event_handlers.get(event.session_id, [])):
            await handler(event)

    async def redeliver_event(self, event: TaskEvent) -> None:
        """Test hook: deliver a duplicate, bypassing publish dedupe (at-least-once delivery)."""
        for handler in list(self._event_handlers.get(event.session_id, [])):
            await handler(event)

    async def publish_cancel(self, request: TaskCancelRequest) -> None:
        self._check()
        for handler in list(self._cancel_handlers):
            await handler(request)

    async def publish_approval(self, decision: ToolApprovalDecision) -> None:
        self._check()
        for handler in list(self._approval_handlers):
            await handler(decision)

    async def consume_tasks(self, handler: TaskHandler, concurrency: int) -> Subscription:
        sem = asyncio.Semaphore(concurrency)
        running: set[asyncio.Task] = set()

        async def run_one(request: TaskRequest, attempt: int) -> None:
            delivery = _MemDelivery(self, request, attempt)
            try:
                await handler(request, delivery)
            except asyncio.CancelledError:
                raise
            except Exception:
                await delivery.nak()
            finally:
                sem.release()

        async def loop() -> None:
            while True:
                request, attempt = await self._queue.get()
                await sem.acquire()
                t = asyncio.create_task(run_one(request, attempt))
                running.add(t)
                t.add_done_callback(running.discard)

        async def cleanup() -> None:
            for t in list(running):
                t.cancel()
            await asyncio.gather(*running, return_exceptions=True)

        return _TaskSub([asyncio.create_task(loop())], cleanup)

    async def subscribe_task_events(self, session_id: str, handler: TaskEventHandler) -> Subscription:
        self._event_handlers[session_id].append(handler)

        async def cleanup() -> None:
            with contextlib.suppress(ValueError):
                self._event_handlers[session_id].remove(handler)

        return _TaskSub([], cleanup)

    async def subscribe_cancels(self, handler: CancelHandler) -> Subscription:
        self._cancel_handlers.append(handler)

        async def cleanup() -> None:
            with contextlib.suppress(ValueError):
                self._cancel_handlers.remove(handler)

        return _TaskSub([], cleanup)

    async def subscribe_approvals(self, handler: ApprovalHandler) -> Subscription:
        self._approval_handlers.append(handler)

        async def cleanup() -> None:
            with contextlib.suppress(ValueError):
                self._approval_handlers.remove(handler)

        return _TaskSub([], cleanup)
