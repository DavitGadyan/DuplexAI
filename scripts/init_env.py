#!/usr/bin/env python3
"""Create ``.env`` from ``.env.example`` with freshly generated secrets.

Never overwrites an existing ``.env``. Secrets are generated locally and are
not printed.
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    env = ROOT / ".env"
    if env.exists():
        print(".env already exists; leaving it untouched.")
        return 0
    text = (ROOT / ".env.example").read_text()
    text = text.replace("replace-with-64-random-hex-chars", secrets.token_hex(32))
    text = text.replace("replace-with-random-password", secrets.token_urlsafe(24).replace("-", "x").replace("_", "y"))
    env.write_text(text)
    env.chmod(0o600)
    print("Wrote .env with a generated JWT secret and database password (mode 600).")
    print("Next: make setup-models PROFILE=cpu-dev ACCEPT=1 && make up && make seed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
