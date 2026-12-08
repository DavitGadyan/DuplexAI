"""Two-agent delegation loop (spec §4.3, §22.2) with the real Reasoning Agent
running in-process on mock models: responsiveness during background work,
concurrent tasks, refinement and supersession, cancellation, deadlines,
duplicate delivery, stale results, tool approval and bus failure."""

from __future__ import annotations

import asyncio

import pytest
from duplex_agent_contracts import TaskEvent, TaskEventType
from duplex_contracts.envelope import utcnow
from duplex_contracts.session import SessionMode
from duplex_contracts.ws import AppEventMessage, TaskCancel
from duplex_core import ids

from tests.harness import attach_worker, make_rig, make_test_config


@pytest.fixture
async def rig():
    r = await make_rig(SessionMode.HYBRID)
    r.worker = await attach_worker(r)
    yield r
    await r.worker.stop()
    await r.close()


def _task_events(rig, task_id=None):
    return [e for e in rig.transport.events if e.event_type.startswith(("task.", "agent.delegate")) and (task_id is None or e.task_id == task_id)]


async def test_delegation_is_acknowledged_then_result_is_spoken_with_citations(rig):
    await rig.text("Compare the last three quarterly reports and explain why revenue declined")
    delegate = await rig.transport.wait_for("agent.delegate")
    task_id = delegate.payload["task_id"]
    # The foreground reply is the acknowledgement, not the answer.
    ack = await rig.transport.wait_for("agent.response.completed")
    assert ack.payload["route"] == "delegate" and "look into" in ack.payload["text"].lower()

    completed = await rig.transport.wait_for("task.completed")
    result = completed.payload["result"]
    assert result["citations"], "result must carry citations"
    assert {c["source_id"] for c in result["citations"]} <= {
        "q1-fy2026-report", "q2-fy2026-report", "q3-fy2026-report", "enterprise-pricing-memo", "customer-success-review"
    }
    assert result["data"]["analytics.revenue"]["largest_decline_segment"] == "enterprise"

    # The result is then spoken as a separate response and shown in the app.
    spoken = await rig.transport.wait_for(
        "agent.response.started", where=lambda e: e.payload["reason"] == "task_result", after=completed.sequence
    )
    done = await rig.transport.wait_for("agent.response.completed", after=spoken.sequence)
    assert done.payload["status"] == "completed" and done.payload["text"].startswith("Here is what I found")
    await rig.idle()

    types = [e.event_type for e in _task_events(rig, task_id)]
    assert types[:3] == ["agent.delegate", "task.queued", "task.started"]
    assert "task.progress" in types and types[-1] == "task.completed"
    actions = {e.payload["action"]["name"] for e in rig.transport.of("agent.action")}
    assert {"ui.show_card", "ui.update_component", "ui.highlight"} <= actions
    card = next(e for e in rig.transport.of("agent.action") if e.payload["action"]["name"] == "ui.show_card")
    assert card.payload["origin"] == "reasoning_agent" and card.payload["action"]["payload"]["citations"]
    tools = [e.payload["tool_name"] for e in rig.transport.of("tool.completed")]
    assert "reports.search" in tools and "analytics.revenue" in tools

    await rig.events.flush()
    stored = rig.store.tasks[task_id]
    assert stored["status"] == "completed" and stored["result"]["answer"]


async def test_foreground_stays_responsive_while_a_task_runs(rig):
    await rig.text("Analyze the enterprise renewals [[delay:1500]]")
    delegate = await rig.transport.wait_for("agent.delegate")
    await rig.transport.wait_for("agent.response.completed")
    # A simple question is answered immediately, while the task is still running.
    await rig.text("hello")
    quick = await rig.transport.wait_for(
        "agent.response.completed", where=lambda e: e.payload["text"] == "Hello! How can I help?"
    )
    task_done = await rig.transport.wait_for("task.completed", timeout=8)
    assert quick.sequence < task_done.sequence, "the foreground reply must not wait for the background task"
    assert task_done.payload["task_id"] == delegate.payload["task_id"]
    await rig.idle(timeout=10)


async def test_multiple_tasks_run_concurrently(rig):
    await rig.text("Analyze enterprise churn [[delay:600]]")
    await rig.transport.wait_for("agent.response.completed")
    await rig.text("Research the pricing memo [[delay:600]]")
    await rig.transport.wait_for("task.queued", where=lambda e: len(rig.transport.of("agent.delegate")) == 2)
    ids_ = [e.payload["task_id"] for e in rig.transport.of("agent.delegate")]
    assert len(set(ids_)) == 2
    # Both are running at the same time.
    await rig.transport.wait_for("task.started", where=lambda e: e.task_id == ids_[1])
    assert len(rig.session.coordinator.active()) == 2
    for tid in ids_:
        await rig.transport.wait_for("task.completed", where=lambda e, tid=tid: e.task_id == tid, timeout=8)
    await rig.idle(timeout=12)


async def test_task_limit_is_enforced_and_spoken(rig):
    for n in range(3):
        await rig.text(f"Analyze topic number {n} [[delay:2500]]")
        await rig.transport.wait_for("agent.delegate", where=lambda e, n=n: len(rig.transport.of("agent.delegate")) == n + 1)
        await rig.transport.wait_for("agent.response.completed", where=lambda e, n=n: len(rig.transport.of("agent.response.completed")) == n + 1)
    await rig.text("Analyze one more thing")
    done = await rig.transport.wait_for(
        "agent.response.completed", where=lambda e: "already working on several things" in e.payload["text"]
    )
    assert done.payload["route"] == "delegate"
    assert len(rig.transport.of("agent.delegate")) == 3
    await rig.session.coordinator.cancel_all("test_cleanup")


async def test_refinement_supersedes_the_running_version_and_stale_result_is_not_spoken(rig):
    await rig.text("Compare the last three quarterly reports [[delay:1200]]")
    first = await rig.transport.wait_for("agent.delegate")
    task_id = first.payload["task_id"]
    await rig.transport.wait_for("agent.response.completed")
    await rig.transport.wait_for("task.started")

    await rig.text("Focus on enterprise revenue")
    second = await rig.transport.wait_for("agent.delegate", after=first.sequence)
    assert second.payload["task_id"] == task_id, "refinement keeps the task ID"
    assert second.payload["task_version"] == 2 and second.payload["supersedes_version"] == 1
    assert "Focus on enterprise revenue" in second.payload["constraints"]

    completed = await rig.transport.wait_for("task.completed", timeout=8)
    assert completed.payload["task_version"] == 2
    assert "enterprise" in completed.payload["result"]["answer"].lower()
    await rig.idle(timeout=10)
    # Exactly one result was spoken, and it is version 2's.
    assert len(rig.transport.of("task.completed")) == 1
    spoken = [e for e in rig.transport.of("agent.response.started") if e.payload["reason"] == "task_result"]
    assert len(spoken) == 1

    # A late result for version 1 (as if the old worker run had not been cancelled in time) is discarded.
    stale = TaskEvent(
        event_id=ids.event_id(), type=TaskEventType.COMPLETED, task_id=task_id, task_version=1, session_id="session_test",
        timestamp=utcnow(), payload={"result": {"answer": "STALE ANSWER", "confidence": 0.9}},
    )
    before = len(rig.transport.of("agent.response.started"))
    await rig.bus.publish_task_event(stale)
    superseded = await rig.transport.wait_for("task.superseded")
    assert superseded.payload == {
        "task_id": task_id, "stale_version": 1, "current_version": 2, "discarded_event_type": "task.completed",
    }
    await asyncio.sleep(0.1)
    assert len(rig.transport.of("agent.response.started")) == before, "a stale result must never be spoken"
    assert not any("STALE" in e.payload.get("text", "") for e in rig.transport.of("agent.response.delta"))
    await rig.events.flush()
    assert rig.store.tasks[task_id]["result"]["answer"] != "STALE ANSWER"


async def test_spoken_cancellation_stops_the_task(rig):
    await rig.text("Analyze the renewal data [[delay:3000]]")
    delegate = await rig.transport.wait_for("agent.delegate")
    await rig.transport.wait_for("agent.response.completed")
    await rig.transport.wait_for("task.started")
    await rig.text("cancel that")
    cancelled = await rig.transport.wait_for("task.cancelled", timeout=5)
    assert cancelled.payload["task_id"] == delegate.payload["task_id"]
    assert "task.cancellation_requested" in rig.transport.types()
    await rig.idle()
    assert "task.completed" not in rig.transport.types()
    assert not [e for e in rig.transport.of("agent.response.started") if e.payload["reason"] == "task_result"]
    assert rig.session.coordinator.active() == []


async def test_client_cancel_message_and_unknown_task(rig):
    await rig.text("Analyze the renewal data [[delay:3000]]")
    delegate = await rig.transport.wait_for("agent.delegate")
    await rig.transport.wait_for("task.started")
    await rig.session.on_message(TaskCancel(type="task.cancel", task_id=delegate.payload["task_id"]))
    await rig.transport.wait_for("task.cancelled", timeout=5)
    await rig.session.on_message(TaskCancel(type="task.cancel", task_id="task_does_not_exist"))
    err = await rig.transport.wait_for("error", where=lambda e: e.payload["code"] == "task_not_active")
    assert err.payload["component"] == "task-coordinator"


async def test_deadline_fails_the_task_and_offers_a_retry():
    config = make_test_config()
    config.tasks.default_deadline_ms = 1000
    rig = await make_rig(SessionMode.HYBRID, config=config)
    worker = await attach_worker(rig)
    try:
        await rig.text("Analyze everything [[delay:6000]]")
        await rig.transport.wait_for("agent.delegate")
        failed = await rig.transport.wait_for("task.failed", timeout=6)
        assert failed.payload["error"]["code"] == "deadline_exceeded"
        spoken = await rig.transport.wait_for(
            "agent.response.completed", where=lambda e: "took too long" in e.payload["text"], timeout=6
        )
        assert "try again" in spoken.payload["text"]
        assert len(rig.transport.of("task.failed")) == 1, "worker and coordinator must not both report the failure"
    finally:
        await worker.stop()
        await rig.close()


async def test_duplicate_task_events_are_ignored(rig):
    await rig.text("Analyze the pricing memo")
    await rig.transport.wait_for("task.completed")
    await rig.idle(timeout=8)
    completed_event = next(e for e in rig.bus.published_events if e.type == TaskEventType.COMPLETED)
    before = len(rig.transport.events)
    await rig.bus.redeliver_event(completed_event)  # at-least-once delivery
    await asyncio.sleep(0.05)
    assert len(rig.transport.events) == before
    assert len(rig.transport.of("task.completed")) == 1


async def test_bus_outage_fails_the_task_visibly_instead_of_losing_it(rig):
    rig.bus.available = False
    await rig.text("Analyze the enterprise segment")
    failed = await rig.transport.wait_for("task.failed")
    assert failed.payload["error"]["code"] == "bus_unavailable"
    done = await rig.transport.wait_for("agent.response.completed")
    assert "couldn't start that" in done.payload["text"]
    assert rig.transport.last("error").payload["code"] == "bus_unavailable"
    await rig.events.flush()
    assert rig.store.tasks[failed.payload["task_id"]]["status"] == "failed"
    rig.bus.available = True


async def test_consequential_tool_waits_for_approval_then_runs(rig):
    await rig.text("Schedule a revenue review with the finance leads")
    requested = await rig.transport.wait_for("tool.requested", where=lambda e: e.payload["requires_approval"])
    assert requested.payload["tool_name"] == "calendar.schedule_review"
    await rig.transport.wait_for("task.waiting_for_tool")
    confirm = await rig.transport.wait_for(
        "agent.action", where=lambda e: e.payload["action"]["name"] == "ui.request_confirmation"
    )
    assert confirm.payload["requires_confirmation"] is True
    assert confirm.payload["tool_execution_id"] == requested.payload["tool_execution_id"]
    assert rig.worker.data.reviews == [], "nothing may happen before approval"

    await rig.session.on_message(
        AppEventMessage(type="app.event", name="app.user_confirmed", payload={"action_id": confirm.payload["action_id"]})
    )
    await rig.transport.wait_for("tool.approved")
    await rig.transport.wait_for("tool.completed", where=lambda e: e.payload["tool_name"] == "calendar.schedule_review")
    await rig.transport.wait_for("task.completed")
    assert len(rig.worker.data.reviews) == 1
    audit_actions = [a["action"] for a in rig.worker.audit.audit_log]
    assert "tool.approved" in audit_actions and "tool.completed" in audit_actions
    await rig.idle(timeout=8)


async def test_declined_tool_does_not_run_and_spoken_no_works(rig):
    await rig.text("Schedule a revenue review with the finance leads")
    await rig.transport.wait_for("agent.action", where=lambda e: e.payload["action"]["name"] == "ui.request_confirmation")
    await rig.idle(timeout=8)  # the approval prompt has been spoken
    await rig.text("no, don't do that")
    denied = await rig.transport.wait_for("tool.denied")
    assert denied.payload["error"]["code"] == "approval_denied"
    await rig.transport.wait_for("task.completed")  # the agent reports that it was not done
    assert rig.worker.data.reviews == []
    assert rig.session.actions.pending == {}
    await rig.idle(timeout=8)


async def test_tool_outside_the_task_allowlist_is_rejected_and_audited(rig):
    from duplex_tools.gateway import ToolContext

    ctx = ToolContext(organization_id="org_test", project_id="proj_test", session_id="session_test", task_id="task_x")
    result = await rig.worker.tools.execute("calendar.schedule_review", {"title": "x y z", "when": "Friday"}, ctx, allowed=["reports.search"])
    assert not result.ok and result.error["code"] == "tool_not_permitted"
    result = await rig.worker.tools.execute("shell.exec", {"cmd": "ls"}, ctx, allowed=["shell.exec"])
    assert not result.ok and result.error["code"] == "tool_not_registered"
    result = await rig.worker.tools.execute("reports.search", {"query": "x"}, ctx, allowed=["reports.search"])
    assert not result.ok and result.error["code"] == "invalid_arguments"
    assert [a["outcome"] for a in rig.worker.audit.audit_log[-3:]] == ["tool_not_permitted", "tool_not_registered", "invalid_arguments"]
    assert rig.worker.data.reviews == []


async def test_cascaded_mode_never_delegates():
    rig = await make_rig(SessionMode.CASCADED)
    try:
        await rig.text("Compare the last three quarterly reports")
        done = await rig.transport.wait_for("agent.response.completed")
        assert done.payload["route"] == "answer"
        assert "agent.delegate" not in rig.transport.types()
    finally:
        await rig.close()
