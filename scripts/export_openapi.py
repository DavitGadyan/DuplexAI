#!/usr/bin/env python3
"""`make openapi`: write the OpenAPI specification to docs/openapi.json."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DUPLEX_PROFILE", "mock")
os.environ.setdefault("DUPLEX_CONFIG", str(ROOT / "infra" / "config" / "platform.yaml"))
os.environ.setdefault("DUPLEX_REGISTRY", str(ROOT / "models" / "registry.yaml"))


def main() -> int:
    from duplex_api.main import create_app

    spec = create_app().openapi()
    out = ROOT / "docs" / "openapi.json"
    out.parent.mkdir(exist_ok=True)
    text = json.dumps(spec, indent=2, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        if not out.exists() or out.read_text() != text:
            print("docs/openapi.json is out of date. Run `make openapi`.")
            return 1
        return 0
    out.write_text(text)
    print(f"wrote {out.relative_to(ROOT)}: {len(spec['paths'])} paths")
    return 0


if __name__ == "__main__":
    sys.exit(main())
