"""Bring-your-own background agent over HTTP (spec §10.1 option 2): the example
agent in examples/http-agent is served on a local port and a task is delegated to it."""

from __future__ import annotations

import asyncio
import importlib.util
import socket

import pytest
import uvicorn
from duplex_agent_contracts import AgentTarget
from duplex_contracts.session import SessionMode
from duplex_core.config import REPO_ROOT
from duplex_voice.base import AgentRuntimeConfig

from tests.harness import attach_worker, make_rig


def _load_example_app():
    spec = importlib.util.spec_from_file_location("http_agent_example", REPO_ROOT / "examples" / "http-agent" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


@pytest.fixture
async def agent_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(_load_example_app(), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    await task


async def test_task_is_delegated_to_an_existing_http_agent(agent_url):
    agent = AgentRuntimeConfig(name="FAQ agent", background_agent=AgentTarget(type="http", endpoint=agent_url))
    rig = await make_rig(SessionMode.HYBRID, agent=agent)
    worker = await attach_worker(rig, ingest=False)
    try:
        await rig.text("Find out what the refund policy says")
        delegate = await rig.transport.wait_for("agent.delegate")
        assert rig.bus.published_tasks[0].agent.type == "http"
        completed = await rig.transport.wait_for("task.completed", timeout=8)
        assert completed.task_id == delegate.payload["task_id"]
        assert "five business days" in completed.payload["result"]["answer"]
        # The customer agent's own progress messages are relayed as normal task events.
        steps = [e.payload["step"] for e in rig.transport.of("task.progress")]
        assert steps == ["searching", "writing"]
        # The platform still owns speech: the result is spoken by the Voice Agent.
        await rig.transport.wait_for("agent.response.started", where=lambda e: e.payload["reason"] == "task_result")
        await rig.idle(timeout=8)
    finally:
        await worker.stop()
        await rig.close()


async def test_unreachable_http_agent_fails_the_task_visibly():
    agent = AgentRuntimeConfig(name="Gone", background_agent=AgentTarget(type="http", endpoint="http://127.0.0.1:9/"))
    rig = await make_rig(SessionMode.HYBRID, agent=agent)
    rig.bus.max_deliver = 1
    rig.config.tasks.max_deliver = 1
    worker = await attach_worker(rig, ingest=False)
    try:
        await rig.text("Find out what the refund policy says")
        failed = await rig.transport.wait_for("task.failed", timeout=8)
        assert failed.payload["error"]["code"] == "agent_unavailable"
        await rig.transport.wait_for("agent.response.completed", where=lambda e: "couldn't finish" in e.payload["text"], timeout=8)
    finally:
        await worker.stop()
        await rig.close()


async def test_external_http_agent_endpoint_is_refused():
    agent = AgentRuntimeConfig(name="External", background_agent=AgentTarget(type="http", endpoint="https://agent.example.com/run"))
    rig = await make_rig(SessionMode.HYBRID, agent=agent)
    worker = await attach_worker(rig, ingest=False)
    try:
        await rig.text("Find out what the refund policy says")
        failed = await rig.transport.wait_for("task.failed", timeout=8)
        assert failed.payload["error"]["code"] == "external_inference_host"
        assert "agent.example.com" in failed.payload["error"]["message"]
    finally:
        await worker.stop()
        await rig.close()
