#!/usr/bin/env python3
"""`make evaluate`: run the scripted scenarios against the running stack and print the summary."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "python-sdk"))
from duplexai import DuplexClient  # noqa: E402


async def main() -> int:
    seed_path = ROOT / ".duplex-seed.json"
    if not seed_path.exists():
        print("No .duplex-seed.json. Run `make seed` first.")
        return 2
    seed = json.loads(seed_path.read_text())["demo"]
    client = DuplexClient(os.environ.get("DUPLEX_TEST_API_URL", "http://127.0.0.1:8080"), seed["api_key"])
    try:
        started = await client.start_evaluation(seed["project_id"], seed["agent_id"], sys.argv[1:] or None)
        print(f"evaluation {started['evaluation_id']} started")
        deadline = time.monotonic() + float(os.environ.get("DUPLEX_EVAL_TIMEOUT", "1800"))
        while time.monotonic() < deadline:
            await asyncio.sleep(3)
            current = await client.get_evaluation(started["evaluation_id"])
            if current["status"] in ("completed", "failed"):
                break
        else:
            print("timed out waiting for the evaluation")
            return 1
        for result in current.get("results", []):
            m = result["metrics"]
            print(f"  {'PASS' if result['passed'] else 'FAIL'}  {result['scenario']}  ({m['checks_passed']}/{m['checks_total']} checks)")
            for turn in m.get("turns", []):
                failed = [name for name, ok in turn["checks"].items() if not ok]
                if failed:
                    print(f"        '{turn['say'][:60]}' route={turn.get('route')} failed: {', '.join(failed)}")
        print(json.dumps(current["summary"], indent=2))
        summary = current["summary"] or {}
        return 0 if current["status"] == "completed" and summary.get("scenarios_passed") == summary.get("scenarios") else 1
    finally:
        await client.aclose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
