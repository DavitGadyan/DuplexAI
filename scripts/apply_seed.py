#!/usr/bin/env python3
"""Host side of ``make seed``: read the seed result from stdin and store it locally.

* ``.env`` gets DUPLEX_API_KEY / DUPLEX_PROJECT_ID / DUPLEX_AGENT_ID for the web app.
* ``.duplex-seed.json`` (git-ignored, mode 600) keeps both organisations' IDs and
  keys for the integration and tenant-isolation tests.

API keys are never echoed. A key is only present in the result when it was just
created; otherwise the values already stored locally are kept.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
SEED = ROOT / ".duplex-seed.json"
MARK = "DUPLEX_SEED_RESULT="


def set_env(text: str, key: str, value: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def main() -> int:
    result = None
    for line in sys.stdin:
        if line.startswith(MARK):
            result = json.loads(line[len(MARK) :])
        else:
            sys.stdout.write(line)
    if result is None:
        print("seed did not produce a result; see the output above", file=sys.stderr)
        return 1
    previous = json.loads(SEED.read_text()) if SEED.exists() else {}
    for name in ("demo", "other"):
        if "api_key" not in result[name] and previous.get(name, {}).get("organization_id") == result[name]["organization_id"]:
            result[name]["api_key"] = previous[name].get("api_key")
    SEED.write_text(json.dumps(result, indent=2) + "\n")
    SEED.chmod(0o600)

    demo = result["demo"]
    text = ENV.read_text() if ENV.exists() else ""
    if demo.get("api_key"):
        text = set_env(text, "DUPLEX_API_KEY", demo["api_key"])
    text = set_env(text, "DUPLEX_PROJECT_ID", demo["project_id"])
    text = set_env(text, "DUPLEX_AGENT_ID", demo["agent_id"])
    ENV.write_text(text)
    ENV.chmod(0o600)
    missing = [n for n in ("demo", "other") if not result[n].get("api_key")]
    print(f"Seeded profile '{result['profile']}'. project={demo['project_id']} agent={demo['agent_id']}")
    print("Stored IDs and API keys in .env and .duplex-seed.json (keys are not printed).")
    if missing:
        print(f"No stored API key for: {', '.join(missing)}. Run `make seed ROTATE=1` to issue new keys.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
