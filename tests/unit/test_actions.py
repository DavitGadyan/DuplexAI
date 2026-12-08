"""Action router (spec §5.3): registration, schema validation, permissions,
confirmation of consequential actions, idempotency and audit."""

from __future__ import annotations

import pytest
from duplex_sessions.events import SessionEventLog, SessionIdentity
from duplex_sessions.store import InMemorySessionStore
from duplex_voice.actions import ActionRouter


@pytest.fixture
async def router_rig():
    store = InMemorySessionStore()
    events = SessionEventLog(SessionIdentity("org", "proj", "session", "conv"), store)
    seen = []
    events.add_listener(seen.append)
    events.start()
    yield ActionRouter(events, store, role="analyst"), seen, store, events
    await events.close()


def types(seen):
    return [e.event_type for e in seen]


async def test_valid_presentation_action_is_sent_and_audited(router_rig):
    router, seen, store, _ = router_rig
    action_id = await router.dispatch("ui.navigate", {"path": "/reports"}, turn_id="turn_1")
    assert action_id and types(seen) == ["agent.action"]
    payload = seen[0].payload
    assert payload["action"] == {"name": "ui.navigate", "payload": {"path": "/reports"}}
    assert payload["kind"] == "presentation" and payload["requires_confirmation"] is False and payload["idempotency_key"]
    assert store.audit_log[-1]["action"] == "action.requested"


@pytest.mark.parametrize("name,payload,reason", [
    ("ui.run_script", {"code": "alert(1)"}, "unregistered"),
    ("eval", {}, "unregistered"),
    ("ui.navigate", {"path": "https://evil.example/phish"}, "schema_invalid"),
    ("ui.navigate", {"path": "//evil.example"}, "schema_invalid"),
    ("ui.navigate", {"path": "javascript:alert(1)"}, "schema_invalid"),
    ("ui.navigate", {"path": "/ok", "onload": "x"}, "schema_invalid"),
    ("ui.show_card", {"body": "no title"}, "schema_invalid"),
    ("ui.populate_form", {"form_id": "f", "values": {"a": {"nested": "object"}}}, "schema_invalid"),
    ("notification.show", {"title": "x", "level": "catastrophic"}, "schema_invalid"),
])
async def test_unregistered_or_malformed_actions_never_reach_the_client(router_rig, name, payload, reason):
    router, seen, store, _ = router_rig
    assert await router.dispatch(name, payload, origin="reasoning_agent") is None
    assert types(seen) == ["agent.action.rejected"], "a rejection is recorded; no agent.action is emitted"
    assert seen[0].payload["reason"] == reason and seen[0].payload["origin"] == "reasoning_agent"
    assert store.audit_log[-1]["action"] == "action.rejected" and store.audit_log[-1]["outcome"] == reason


async def test_role_without_permission_is_refused():
    store = InMemorySessionStore()
    events = SessionEventLog(SessionIdentity("org", "proj", "session", "conv"), store)
    seen = []
    events.add_listener(seen.append)
    router = ActionRouter(events, store, role="user")  # workflow.* needs analyst or admin
    assert await router.dispatch("workflow.start", {"workflow": "refund"}) is None
    assert seen[0].payload["reason"] == "not_permitted"
    assert router.pending == {}


async def test_consequential_action_waits_for_confirmation_then_runs_once(router_rig):
    router, seen, store, _ = router_rig
    confirm_id = await router.dispatch("workflow.start", {"workflow": "quarterly-close"}, task_id="task_1")
    # Only the confirmation request went out. The workflow action itself did not.
    assert [e.payload["action"]["name"] for e in seen] == ["ui.request_confirmation"]
    assert seen[0].payload["requires_confirmation"] is True and confirm_id in router.pending

    await router.resolve_confirmation(confirm_id, True, decided_by="user_ui")
    names = [e.payload["action"]["name"] for e in seen if e.event_type == "agent.action"]
    assert names == ["ui.request_confirmation", "workflow.start"]
    assert seen[-1].payload["kind"] == "side_effect" and router.pending == {}
    # Confirming again does nothing: there is nothing pending.
    assert await router.resolve_confirmation(confirm_id, True) is None
    assert len([e for e in seen if e.event_type == "agent.action"]) == 2
    assert [a["action"] for a in store.audit_log] == ["action.confirmation_requested", "action.confirmed", "action.requested"]


async def test_declined_consequential_action_never_runs(router_rig):
    router, seen, store, _ = router_rig
    confirm_id = await router.dispatch("workflow.cancel", {"workflow_run_id": "run_9"})
    await router.resolve_confirmation(confirm_id, False)
    assert [e.payload["action"]["name"] for e in seen] == ["ui.request_confirmation"]
    assert store.audit_log[-1]["action"] == "action.declined"


async def test_retried_action_is_deduplicated(router_rig):
    router, seen, _, _ = router_rig
    first = await router.dispatch("ui.highlight", {"target": "segment:enterprise"}, task_id="task_1")
    again = await router.dispatch("ui.highlight", {"target": "segment:enterprise"}, task_id="task_1")
    assert first == again and len(seen) == 1
    # A different payload, or an explicit different key, is a different action.
    other = await router.dispatch("ui.highlight", {"target": "segment:smb"}, task_id="task_1")
    assert other != first and len(seen) == 2


async def test_result_reports_are_recorded_once_and_unknown_ids_ignored(router_rig):
    router, seen, store, _ = router_rig
    action_id = await router.dispatch("ui.open_modal", {"modal": "source-viewer"})
    assert await router.record_result(action_id, True, {"opened": True}) is True
    assert await router.record_result(action_id, False, error="late duplicate") is False
    assert await router.record_result("act_unknown", True) is False
    assert types(seen) == ["agent.action", "app.action.completed"]
    assert store.audit_log[-1]["action"] == "action.completed"


async def test_tool_confirmation_calls_back_with_the_decision_and_is_cancelled_with_its_task(router_rig):
    router, seen, _, _ = router_rig
    decisions = []

    async def on_decision(approved: bool) -> None:
        decisions.append(approved)

    await router.request_confirmation(title="Allow calendar.schedule_review?", message="…", kind="tool", on_decision=on_decision,
                                      task_id="task_1", tool_execution_id="texec_1")
    assert seen[-1].payload["tool_execution_id"] == "texec_1"
    await router.cancel_pending_for_task("task_1")  # the task ended while the dialog was open
    assert decisions == [False] and router.pending == {}
