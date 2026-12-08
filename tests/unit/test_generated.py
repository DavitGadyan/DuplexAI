"""Generated artefacts must match their sources: the TypeScript client types and JSON
Schema come from the Python contracts, and docs/openapi.json comes from the API."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_typescript_types_and_json_schema_are_up_to_date():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "export_schemas.py"), "--check"], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_openapi_document_is_up_to_date_and_covers_the_spec_endpoints():
    import json

    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "export_openapi.py"), "--check"], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    paths = json.loads((ROOT / "docs" / "openapi.json").read_text())["paths"]
    for method, path in (
        ("post", "/v1/sessions"), ("get", "/v1/sessions/{session_id}"), ("post", "/v1/sessions/{session_id}/token"),
        ("post", "/v1/sessions/{session_id}/end"), ("get", "/v1/sessions/{session_id}/events"), ("get", "/v1/sessions/{session_id}/tasks"),
        ("get", "/v1/tasks/{task_id}"), ("post", "/v1/tasks/{task_id}/cancel"), ("post", "/v1/agents"), ("get", "/v1/agents/{agent_id}"),
        ("patch", "/v1/agents/{agent_id}"), ("post", "/v1/providers"), ("get", "/v1/providers"), ("post", "/v1/tools"),
        ("post", "/v1/evaluations"), ("get", "/v1/evaluations/{evaluation_id}"),
    ):
        assert method in paths.get(path, {}), f"{method.upper()} {path} is missing from the OpenAPI document"
