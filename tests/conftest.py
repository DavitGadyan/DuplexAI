"""Shared fixtures for tests that talk to a running stack (``make up-mock`` / ``make up``)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_URL = os.environ.get("DUPLEX_TEST_API_URL", "http://127.0.0.1:8080")


def _seed() -> dict:
    path = ROOT / ".duplex-seed.json"
    if not path.exists():
        pytest.skip("no .duplex-seed.json: run `make up-mock && make seed PROFILE=mock` first")
    return json.loads(path.read_text())


@pytest.fixture(scope="session")
def seed() -> dict:
    return _seed()


@pytest.fixture
async def client(seed):
    from duplexai import DuplexClient

    c = DuplexClient(API_URL, seed["demo"]["api_key"])
    try:
        await c.request("GET", "/v1/projects")
    except Exception as exc:  # noqa: BLE001
        await c.aclose()
        pytest.skip(f"API not reachable at {API_URL}: {exc}")
    yield c
    await c.aclose()


@pytest.fixture
async def other_client(seed):
    from duplexai import DuplexClient

    c = DuplexClient(API_URL, seed["other"]["api_key"])
    yield c
    await c.aclose()


@pytest.fixture
async def session(client, seed):
    """A hybrid session that is always ended afterwards."""
    created = []

    async def make(mode: str = "hybrid", **kwargs):
        s = await client.create_session(project_id=seed["demo"]["project_id"], agent_id=seed["demo"]["agent_id"], mode=mode,
                                        context=kwargs.pop("context", {"page": "/", "user_role": "analyst"}), **kwargs)
        created.append(s["session_id"])
        return s

    yield make
    for sid in created:
        try:
            await client.end_session(sid)
        except Exception:  # noqa: BLE001
            pass
