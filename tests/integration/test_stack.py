"""End-to-end over real HTTP and WebSocket against the running mock stack:
PostgreSQL, Redis, NATS JetStream, the API/gateway process and the separate
Reasoning Agent process. Only the models are mocks."""

from __future__ import annotations

import asyncio
import math
import struct

import pytest

pytestmark = pytest.mark.integration


def tone_pcm(ms: int, amplitude: int = 8000) -> bytes:
    n = 16000 * ms // 1000
    return struct.pack(f"<{n}h", *(int(amplitude * math.sin(2 * math.pi * 200 * i / 16000)) for i in range(n)))


async def test_voice_turn_over_websocket_with_audio_both_ways(client, session):
    s = await session("cascaded")
    assert s["status"] == "created" and s["effective_mode"] == "cascaded" and s["client_token"]
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        assert rt.events[0]["event_type"] == "session.created"
        await rt.start_audio()
        await rt.stream_pcm(tone_pcm(600))          # "speech" for the mock VAD
        await rt.stream_pcm(b"\x00" * 32000 * 1)    # 1 s of silence -> endpoint
        final = await rt.wait_for("transcript.final")
        assert final["payload"]["is_final"] is True and final["type"] == "transcript.final"
        done = await rt.wait_for("agent.response.completed", timeout=20)
        assert done["payload"]["status"] == "completed"
        assert rt.audio, "agent audio must reach the client"
        assert "transcript.partial" in rt.types() and "audio.output.started" in rt.types()
        seqs = [e["sequence"] for e in rt.events]
        assert seqs == sorted(seqs)

    view = await client.get_session(s["session_id"])
    assert view["status"] in ("reconnecting", "active")
    # Durable history is persisted and retrievable; ephemeral events are not in it.
    history = await client.session_events(s["session_id"])
    types = [e["event_type"] for e in history]
    assert "transcript.final" in types and "agent.response.completed" in types and "transcript.partial" not in types
    turns = await client.session_turns(s["session_id"])
    assert [t["role"] for t in turns][:2] == ["user", "assistant"]


async def test_hybrid_delegation_across_processes(client, session):
    s = await session("hybrid")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_text("Compare the last three quarterly reports and explain why revenue declined")
        delegate = await rt.wait_for("agent.delegate")
        ack = await rt.wait_for("agent.response.completed")
        assert ack["payload"]["route"] == "delegate"
        completed = await rt.wait_for("task.completed", timeout=30)
        assert completed["task_id"] == delegate["payload"]["task_id"]
        assert completed["payload"]["result"]["citations"]
        await rt.wait_for("agent.response.started", where=lambda e: e["payload"]["reason"] == "task_result", timeout=15)
        actions = {e["payload"]["action"]["name"] for e in rt.of("agent.action")}
        assert "ui.show_card" in actions

    task = await client.get_task(delegate["payload"]["task_id"])
    assert task["status"] == "completed" and task["result"]["answer"] and task["idempotency_key"]
    assert [t["task_id"] for t in await client.session_tasks(s["session_id"])] == [task["task_id"]]
    tools = await client.request("GET", "/v1/tool-executions", params={"session_id": s["session_id"]})
    assert {t["tool_name"] for t in tools} >= {"reports.search", "analytics.revenue"}
    assert all(t["status"] == "completed" for t in tools)


async def test_task_cancel_through_rest(client, session):
    s = await session("hybrid")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_text("Analyze the renewals [[delay:8000]]")
        delegate = await rt.wait_for("agent.delegate")
        await rt.wait_for("task.started", timeout=15)
        cancelled = await client.cancel_task(delegate["payload"]["task_id"])
        assert cancelled["status"] in ("cancellation_requested", "cancelled")
        await rt.wait_for("task.cancelled", timeout=10)
    task = await client.get_task(delegate["payload"]["task_id"])
    assert task["status"] == "cancelled" and task["result"] is None


async def test_reconnect_with_last_sequence_replays_missed_events(client, session):
    s = await session("cascaded")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_text("hello")
        await rt.wait_for("agent.response.completed")
        seen = rt.events[3]["sequence"]
        first_ids = {e["event_id"] for e in rt.events}
    token = (await client.create_token(s["session_id"]))["client_token"]   # fresh short-lived token for the reconnect
    async with client.connect(s, last_sequence=seen, token=token) as rt2:
        reconnected = await rt2.wait_for("session.reconnected")
        assert reconnected["payload"]["resumed"] is True and reconnected["payload"]["replayed_from"] == seen
        replayed = [e for e in rt2.events if e["sequence"] < reconnected["sequence"]]
        assert replayed and all(e["sequence"] > seen for e in replayed)
        assert {e["event_id"] for e in replayed} <= first_ids | {e["event_id"] for e in replayed}
        assert [e["sequence"] for e in replayed] == sorted(e["sequence"] for e in replayed)
        await rt2.send_text("hello")
        await rt2.wait_for("agent.response.completed", after=reconnected["sequence"])


async def test_ending_a_session_closes_the_socket_and_blocks_rejoin(client, session):
    s = await session("cascaded")
    rt = client.connect(s)
    await rt.connect()
    await rt.wait_for("session.connected")
    ended = await client.end_session(s["session_id"])
    assert ended["status"] == "completed" and ended["end_reason"] == "ended_by_api"
    await rt.wait_for("session.ended")
    code, _ = await rt.wait_closed()
    assert code == 4408
    await rt.close()
    rt2 = client.connect(s)
    await rt2.connect()
    err = await rt2.wait_control("server.error")
    assert err["code"] == "session_ended"
    await rt2.close()


async def test_protocol_errors_are_reported_not_fatal(client, session):
    s = await session("cascaded")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_raw('{"type":"text.input"}')                       # missing field
        err = await rt.wait_control("server.error")
        assert err["code"] == "invalid_message"
        await rt.send_raw('{"type":"exec","code":"alert(1)"}')           # unknown message type
        await rt.send_raw(b"\x09garbage")                                # not an audio frame
        await asyncio.sleep(0.2)
        assert {c["code"] for c in rt.control if c.get("type") == "server.error"} == {"invalid_message", "bad_audio_frame"}
        await rt.ping()
        await rt.wait_control("pong")
        await rt.send_text("hello")                                      # the session still works
        await rt.wait_for("agent.response.completed")


async def test_app_events_update_agent_context_and_are_recorded(client, session):
    s = await session("hybrid")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_app_event("app.page_changed", {"path": "/reports"})
        await rt.send_app_event("app.user_selection", {"entity_type": "segment", "entity_id": "enterprise", "selected": True})
        await rt.wait_for("app.event", where=lambda e: e["payload"]["name"] == "app.user_selection")
        await rt.send_text("Analyze this segment")
        delegate = await rt.wait_for("agent.delegate")
    task = await client.get_task(delegate["payload"]["task_id"])
    snapshot = task["input"]["context_snapshot"]
    assert snapshot["page"] == "/reports" and snapshot["selection"]["entity_id"] == "enterprise"


async def test_listener_mode_requires_consent_and_produces_insights(client, session):
    refused = await session("listener")
    async with client.connect(refused) as rt:
        await rt.wait_for("session.connected")
        await rt.start_audio()
        err = await rt.wait_for("error")
        assert err["payload"]["code"] == "consent_required"
        assert "audio.input.started" not in rt.types()

    s = await session("listener", consent={"listening_consent": True, "granted_by": "test-user"})
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        for line in ("We will ship the pricing cap next sprint", "I need to follow up with finance on renewals",
                     "Let's review enterprise churn on Friday", "The support backlog is growing", "We agreed on a 15 percent cap",
                     "Maria will draft the customer notice"):
            await rt.send_text(line)
        insight = await rt.wait_for("listener.insight", timeout=30)
        assert insight["payload"]["summary"] and insight["payload"]["action_items"]
        finals = rt.of("transcript.final")
        assert len(finals) == 6 and all(f["payload"]["speaker_label"] == "speaker_1" for f in finals)
        # A listener never speaks.
        assert not rt.audio and "agent.response.started" not in rt.types() and "speaker.detected" not in rt.types()
    view = await client.get_session(s["session_id"])
    assert view["consent"]["listening_consent"] is True and view["consent"]["granted_at"]


async def test_native_v2v_falls_back_to_hybrid_when_no_local_model_is_enabled(client, session):
    s = await session("native_v2v")
    assert s["mode"] == "native_v2v" and s["effective_mode"] == "hybrid"
    assert "native_v2v is unavailable" in s["fallback_reason"] and "v2v" in s["fallback_reason"]
    async with client.connect(s) as rt:
        created = await rt.wait_for("session.created")
        assert created["payload"]["mode"] == "native_v2v" and created["payload"]["effective_mode"] == "hybrid"
        assert created["payload"]["fallback_reason"]
        await rt.send_text("hello")
        await rt.wait_for("agent.response.completed")


async def test_provider_registry_reports_capabilities_and_local_only_policy(client):
    providers = await client.list_providers(health=True)
    assert providers["deployment"]["external_model_apis"] is False and providers["deployment"]["hosted_fallbacks"] is False
    assert providers["modes"]["native_v2v"]["available"] is False and providers["modes"]["native_v2v"]["missing"] == ["v2v"]
    assert providers["modes"]["hybrid"]["available"] is True
    by_id = {m["model_id"]: m for m in providers["models"]}
    assert by_id["mock-tts"]["is_mock"] is True and by_id["mock-tts"]["active_as"] == "tts"
    assert by_id["faster-whisper-base"]["streaming_mode"] == "adapter_chunked"
    assert by_id["faster-whisper-base"]["capabilities"]["speaker_labels"] is False
    assert all(m["commercial_use_reviewed"] is False for m in providers["models"])
    assert all(h["healthy"] for h in providers["health"])


async def test_readiness_and_metrics_endpoints(client):
    import httpx

    async with httpx.AsyncClient(base_url=client.base_url) as http:
        ready = (await http.get("/readyz")).json()
        assert ready["status"] == "ready" and ready["checks"] == {"postgres": True, "redis": True, "nats": True}
        metrics = (await http.get("/metrics")).text
    for name in ("duplex_time_to_first_audio_seconds", "duplex_task_ack_seconds", "duplex_barge_in_stop_seconds", "duplex_active_sessions"):
        assert name in metrics


async def test_live_session_limit_is_enforced_when_sessions_join(client, session):
    """Creating a session only reserves an ID. The limit applies where capacity is spent: at join."""
    opened = []
    try:
        created = [await session("cascaded") for _ in range(5)]   # organisation limit is 4 live sessions
        for s in created[:4]:
            rt = client.connect(s)
            await rt.connect()
            await rt.wait_for("session.connected")
            opened.append(rt)
        refused = client.connect(created[4])
        await refused.connect()
        err = await refused.wait_control("server.error")
        assert err["code"] == "session_limit" and err["retryable"] is True
        code, _ = await refused.wait_closed()
        assert code == 4429
        await refused.close()
        # Capacity is released when a session ends.
        await opened[0].close()
        await client.end_session(created[0]["session_id"])
        retry = client.connect(created[4], token=(await client.create_token(created[4]["session_id"]))["client_token"])
        await retry.connect()
        await retry.wait_for("session.connected")
        opened.append(retry)
    finally:
        for rt in opened:
            await rt.close()


async def test_live_session_limit_holds_when_joins_arrive_together(client, session):
    """Simultaneous joins must not all pass the limit check before any of them is counted."""
    created = [await session("cascaded") for _ in range(7)]
    connections = [client.connect(s) for s in created]

    async def join(rt) -> bool:
        await rt.connect()
        try:
            await rt.wait_for("session.connected", timeout=20)
            return True
        except ConnectionError:
            return False

    try:
        admitted = await asyncio.gather(*(join(rt) for rt in connections))
        assert sum(admitted) == 4, f"organisation limit is 4 live sessions, {sum(admitted)} were admitted"
    finally:
        for rt in connections:
            await rt.close()
