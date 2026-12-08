"""Security checks against the running stack: authentication, tenant isolation,
client token scope, and that secrets never appear in API responses (spec §15, §20)."""

from __future__ import annotations

import json
import time

import httpx
import jwt
import pytest
from duplexai import DuplexApiError

pytestmark = pytest.mark.integration


async def test_api_requires_a_valid_key(client):
    async with httpx.AsyncClient(base_url=client.base_url) as http:
        assert (await http.get("/v1/sessions")).status_code == 401
        assert (await http.get("/v1/sessions", headers={"Authorization": "Bearer nope"})).status_code == 401
        forged = await http.get("/v1/sessions", headers={"Authorization": "Bearer dpx_deadbeef_" + "x" * 40})
        assert forged.status_code == 401 and forged.json()["error"]["code"] == "unauthorized"
        # Operational endpoints carry no tenant data and need no key.
        assert (await http.get("/healthz")).status_code == 200


async def test_one_tenant_cannot_see_or_touch_another_tenants_resources(client, other_client, session, seed):
    s = await session("hybrid")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_text("Analyze the pricing memo")
        delegate = await rt.wait_for("agent.delegate")
        await rt.wait_for("task.completed", timeout=30)
    sid, tid = s["session_id"], delegate["payload"]["task_id"]

    # Every cross-tenant read or write is a 404: existence is not leaked.
    for method, path in (
        ("GET", f"/v1/sessions/{sid}"), ("GET", f"/v1/sessions/{sid}/events"), ("GET", f"/v1/sessions/{sid}/turns"),
        ("GET", f"/v1/sessions/{sid}/tasks"), ("POST", f"/v1/sessions/{sid}/token"), ("POST", f"/v1/sessions/{sid}/end"),
        ("DELETE", f"/v1/sessions/{sid}"), ("GET", f"/v1/tasks/{tid}"), ("POST", f"/v1/tasks/{tid}/cancel"),
        ("GET", f"/v1/agents/{seed['demo']['agent_id']}"),
        ("GET", f"/v1/tools?project_id={seed['demo']['project_id']}"),
        ("GET", f"/v1/demo/revenue?project_id={seed['demo']['project_id']}"),
        ("GET", f"/v1/demo/reports/q3-fy2026-report?project_id={seed['demo']['project_id']}"),
    ):
        with pytest.raises(DuplexApiError) as exc:
            await other_client.request(method, path)
        assert exc.value.status == 404, f"{method} {path} returned {exc.value.status}"

    # Listings only ever contain the caller's own rows.
    assert sid not in {x["session_id"] for x in await other_client.list_sessions()}
    assert tid not in {x["task_id"] for x in await other_client.request("GET", "/v1/tasks")}
    assert all(a["project_id"] == seed["other"]["project_id"] for a in await other_client.list_agents())
    # The other tenant has tool executions of its own; none of them may be this tenant's.
    foreign = await other_client.request("GET", "/v1/tool-executions", params={"limit": 500})
    assert not [x for x in foreign if x["session_id"] == sid or x["task_id"] == tid]
    assert not await other_client.request("GET", "/v1/tool-executions", params={"session_id": sid})

    # And the other tenant cannot create a session against this tenant's project or agent.
    with pytest.raises(DuplexApiError) as exc:
        await other_client.create_session(project_id=seed["demo"]["project_id"], agent_id=seed["demo"]["agent_id"])
    assert exc.value.status == 404
    with pytest.raises(DuplexApiError) as exc:
        await other_client.create_session(project_id=seed["other"]["project_id"], agent_id=seed["demo"]["agent_id"])
    assert exc.value.status == 404

    # The session is untouched.
    assert (await client.get_session(sid))["status"] != "completed"
    assert (await client.get_task(tid))["status"] == "completed"


async def test_retrieval_is_tenant_scoped(other_client, seed):
    """The other organisation has no corpus: its agent must not retrieve the demo organisation's documents."""
    s = await other_client.create_session(project_id=seed["other"]["project_id"], agent_id=seed["other"]["agent_id"], mode="hybrid")
    try:
        async with other_client.connect(s) as rt:
            await rt.wait_for("session.connected")
            await rt.send_text("Compare the last three quarterly reports")
            done = await rt.wait_for("task.completed", timeout=30)
            result = done["payload"]["result"]
            assert result["citations"] == [] and result["key_findings"] == []
            assert result["confidence"] <= 0.3
    finally:
        await other_client.end_session(s["session_id"])


async def test_client_token_is_session_scoped_short_lived_and_not_an_api_key(client, session, seed):
    a = await session("cascaded")
    b = await session("cascaded")
    claims = jwt.decode(a["client_token"], options={"verify_signature": False})
    assert claims["sid"] == a["session_id"] and claims["aud"] == "duplex.realtime"
    assert 0 < claims["exp"] - time.time() <= 900 + 5
    assert seed["demo"]["api_key"] not in json.dumps(a)

    # A session token is not accepted by the REST API.
    async with httpx.AsyncClient(base_url=client.base_url) as http:
        resp = await http.get("/v1/sessions", headers={"Authorization": f"Bearer {a['client_token']}"})
        assert resp.status_code == 401

    # A token for session A joins session A, whatever else the client claims.
    async with client.connect(b, token=a["client_token"]) as rt:
        connected = await rt.wait_for("session.connected")
        assert connected["session_id"] == a["session_id"]

    # Tampered and garbage tokens are refused with a 4401 close.
    for bad in (a["client_token"][:-4] + "AAAA", "not-a-token", jwt.encode({**claims, "sid": b["session_id"]}, "wrong-secret" * 4, algorithm="HS256")):
        rt = client.connect(a, token=bad)
        await rt.connect()
        err = await rt.wait_control("server.error")
        assert err["code"] == "token_invalid"
        code, _ = await rt.wait_closed()
        assert code == 4401
        await rt.close()


async def test_expired_token_is_refused_and_a_new_one_can_be_issued(client, session):
    s = await session("cascaded")
    claims = jwt.decode(s["client_token"], options={"verify_signature": False})
    # We cannot sign an expired token without the server secret, so check the server's own verdict
    # on a token that is structurally valid but signed with a different key and already expired.
    expired = jwt.encode({**claims, "exp": int(time.time()) - 10}, "k" * 64, algorithm="HS256")
    rt = client.connect(s, token=expired)
    await rt.connect()
    err = await rt.wait_control("server.error")
    assert err["code"] in ("token_invalid", "token_expired")
    await rt.close()
    fresh = await client.create_token(s["session_id"])
    assert fresh["client_token"] != s["client_token"]
    async with client.connect(s, token=fresh["client_token"]) as rt:
        await rt.wait_for("session.connected")


async def test_first_message_must_be_join(client, session):
    import websockets

    s = await session("cascaded")
    async with websockets.connect(s["transport"]["connection_url"]) as ws:
        await ws.send(json.dumps({"type": "text.input", "text": "hello"}))
        err = json.loads(await ws.recv())
        assert err["type"] == "server.error" and err["code"] == "join_required"


async def test_responses_never_contain_secrets_or_inference_endpoints(client, seed, session):
    s = await session("hybrid")
    blobs = [
        json.dumps(await client.list_providers(health=True)),
        json.dumps(await client.list_agents()),
        json.dumps(await client.get_session(s["session_id"])),
        json.dumps(await client.request("GET", "/v1/tools", params={"project_id": seed["demo"]["project_id"]})),
        json.dumps(await client.request("GET", "/v1/audit")),
    ]
    joined = "\n".join(blobs)
    assert seed["demo"]["api_key"] not in joined and seed["other"]["api_key"] not in joined
    for needle in ("key_hash", "DUPLEX_JWT_SECRET", "POSTGRES_PASSWORD", "postgresql+asyncpg://"):
        assert needle not in joined
    # Internal model endpoints are not part of any client-visible payload.
    for host in ("llm-voice:8001", "llm-reasoning:8002", "stt:8003", "tts:8004"):
        assert host not in joined


async def test_agent_config_rejects_external_agent_endpoint_and_unknown_keys(client, seed):
    base = {"default_mode": "hybrid"}
    with pytest.raises(DuplexApiError) as exc:
        await client.create_agent(seed["demo"]["project_id"], "bad", {**base, "background_agent": {"type": "http", "endpoint": "https://api.openai.com/v1"}})
    assert exc.value.status == 422 and exc.value.code == "external_inference_host"
    with pytest.raises(DuplexApiError) as exc:
        await client.create_agent(seed["demo"]["project_id"], "bad", {**base, "pages": {"evil": "https://example.com/"}})
    assert exc.value.code == "invalid_agent_config"
    with pytest.raises(DuplexApiError) as exc:
        await client.create_agent(seed["demo"]["project_id"], "bad", {**base, "sytem_prompt": "typo"})
    assert exc.value.code == "invalid_request"
    with pytest.raises(DuplexApiError) as exc:
        await client.create_agent(seed["demo"]["project_id"], "bad", {**base, "features": {"speaker_labels": True}})
    assert exc.value.code == "capability_unsupported" and "speaker_labels" in exc.value.message


async def test_hosted_providers_cannot_be_registered(client):
    record = {
        "model_id": "hosted-gpt", "capability": "voice_llm", "model_family": "hosted", "checkpoint": "x", "model_revision": "x",
        "weights_path": "", "runtime": "http", "adapter": "hosted:openai",
    }
    with pytest.raises(DuplexApiError) as exc:
        await client.request("POST", "/v1/providers", json={"record": record})
    assert exc.value.status == 422 and exc.value.code == "hosted_provider_disabled"
    with pytest.raises(DuplexApiError) as exc:
        await client.request("POST", "/v1/providers", json={"record": {**record, "adapter": "openai_compat", "commercial_use_reviewed": True}})
    assert exc.value.code == "review_flag_not_settable"


async def test_recording_cannot_be_enabled(client, seed):
    with pytest.raises(DuplexApiError) as exc:
        await client.request("POST", "/v1/sessions", json={
            "project_id": seed["demo"]["project_id"], "agent_id": seed["demo"]["agent_id"], "recording": {"enabled": True}})
    assert exc.value.code == "recording_not_available"
    s = await client.create_session(project_id=seed["demo"]["project_id"], agent_id=seed["demo"]["agent_id"])
    assert (await client.get_session(s["session_id"]))["recording_enabled"] is False
    await client.end_session(s["session_id"])


async def test_session_deletion_removes_history(client, session):
    s = await session("cascaded")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.send_text("hello")
        await rt.wait_for("agent.response.completed")
    assert await client.session_events(s["session_id"])
    await client.delete_session(s["session_id"])
    for path in (f"/v1/sessions/{s['session_id']}", f"/v1/sessions/{s['session_id']}/events", f"/v1/sessions/{s['session_id']}/turns"):
        with pytest.raises(DuplexApiError) as exc:
            await client.request("GET", path)
        assert exc.value.status == 404
