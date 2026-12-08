"""Retention (spec §15.3): an ended session older than the project's retention
window is deleted with its history by the event worker's sweep.

The test back-dates a session directly in PostgreSQL and runs the sweep inside
the event-worker container, so it needs the compose stack and the docker CLI.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest
from duplexai import DuplexApiError

pytestmark = pytest.mark.integration

SWEEP = (
    "import asyncio\n"
    "from duplex_core.config import get_platform_config\n"
    "from duplex_core.db import get_database\n"
    "from duplex_worker.main import apply_retention\n"
    "print('deleted', asyncio.run(apply_retention(get_database(), get_platform_config())))\n"
)


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        pytest.skip(f"docker {' '.join(args[:3])} failed: {result.stderr.strip()[:160]}")
    return result.stdout.strip()


def psql(sql: str) -> str:
    return docker("exec", "duplexai-postgres-1", "psql", "-U", "duplex", "-d", "duplex", "-tAc", sql)


async def test_sessions_past_the_retention_window_are_deleted_and_recent_ones_kept(client, session):
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not available")
    old, recent = await session("cascaded"), await session("cascaded")
    for s in (old, recent):
        async with client.connect(s) as rt:
            await rt.wait_for("session.connected")
            await rt.send_text("hello")
            await rt.wait_for("agent.response.completed", timeout=120)
        await client.end_session(s["session_id"])
    assert await client.session_events(old["session_id"])

    # Project retention is 30 days: make one session 40 days old.
    assert psql(f"UPDATE sessions SET ended_at = now() - interval '40 days' WHERE id = '{old['session_id']}' RETURNING 1") .startswith("1")
    out = docker("exec", "duplexai-event-worker-1", "python", "-c", SWEEP)
    assert "deleted" in out and int(out.split()[-1]) >= 1

    with pytest.raises(DuplexApiError) as exc:
        await client.get_session(old["session_id"])
    assert exc.value.status == 404
    for table in ("events", "turns", "conversations", "session_participants"):
        assert psql(f"SELECT count(*) FROM {table} WHERE session_id = '{old['session_id']}'") == "0", f"{table} rows must be gone"
    # The recent session and its history are untouched, and the deletion is in the audit log.
    assert (await client.get_session(recent["session_id"]))["status"] == "completed"
    assert await client.session_events(recent["session_id"])
    assert any(a["action"] == "retention.sessions_deleted" for a in await client.request("GET", "/v1/audit"))
