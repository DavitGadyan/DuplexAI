"""Bring your own background agent (spec §10.1 option 2, §12.3).

Wrap an existing agent (a LangGraph graph, a RAG chain, plain Python) as an
HTTP endpoint the platform's Reasoning Agent can delegate to. The platform
keeps owning the voice session, the task lifecycle, deadlines, cancellation and
stale-result protection; your agent only does the work.

    from duplexai.agent import BackgroundAgent

    agent = BackgroundAgent()

    @agent.task
    async def handle(task, progress):
        await progress("searching", "Looking through the knowledge base", percent=30)
        answer = await my_existing_agent.ainvoke(task["input"]["user_request"])
        return {"answer": answer, "confidence": 0.8}

    app = agent.asgi()      # uvicorn my_module:app

Wire contract (what ``asgi()`` implements)
------------------------------------------
``POST /`` with the task request JSON (see ``duplex_agent_contracts.TaskRequest``).
The response is NDJSON, one object per line:

    {"type": "progress", "step": "...", "message": "...", "percent": 30}     zero or more
    {"type": "result", "result": {"answer": "...", "key_findings": [], "confidence": 0.8, "citations": []}}
    {"type": "error", "message": "..."}                                       instead of result, on failure

The result must match the platform's ``ReasoningResult`` schema. Only ``answer``
is required. If the platform closes the connection (cancellation or deadline),
the handler is cancelled.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

ProgressFn = Callable[..., Awaitable[None]]
TaskHandler = Callable[[dict[str, Any], ProgressFn], Awaitable[dict[str, Any]]]


class BackgroundAgent:
    def __init__(self) -> None:
        self._handler: TaskHandler | None = None

    def task(self, fn: TaskHandler) -> TaskHandler:
        self._handler = fn
        return fn

    async def stream(self, request: dict[str, Any]) -> AsyncIterator[str]:
        """Run the handler and yield NDJSON lines."""
        if self._handler is None:
            yield json.dumps({"type": "error", "message": "no task handler registered"}) + "\n"
            return
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def progress(step: str, message: str = "", percent: int | None = None) -> None:
            await queue.put({"type": "progress", "step": step, "message": message, "percent": percent})

        async def run() -> None:
            try:
                result = await self._handler(request, progress)
                await queue.put({"type": "result", "result": result})
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - report to the platform as a structured error
                await queue.put({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:300]})
            finally:
                await queue.put(None)

        runner = asyncio.create_task(run())
        try:
            while (item := await queue.get()) is not None:
                yield json.dumps(item) + "\n"
        finally:
            # Client went away (cancel or deadline): stop the work.
            runner.cancel()

    def asgi(self):
        """An ASGI application (Starlette) serving ``POST /`` and ``GET /health``."""
        from starlette.applications import Starlette
        from starlette.responses import JSONResponse, StreamingResponse
        from starlette.routing import Route

        async def health(_request):
            return JSONResponse({"status": "ok"})

        async def handle(request):
            try:
                body = await request.json()
            except ValueError:
                return JSONResponse({"error": "request body must be a JSON task request"}, status_code=400)
            return StreamingResponse(self.stream(body), media_type="application/x-ndjson")

        return Starlette(routes=[Route("/health", health), Route("/", handle, methods=["POST"])])
