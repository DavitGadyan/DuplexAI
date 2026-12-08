#!/usr/bin/env python3
"""`make licenses`: compare the registry's licence fields with the upstream model cards (spec §22.9).

For every registry entry that names a Hugging Face repository this checks that

* the pinned revision exists upstream, and
* the licence tag on the model card equals ``license_weights`` in the registry.

It is a release gate against the registry drifting from upstream, nothing more.
It does not decide whether a licence permits your use: ``commercial_use_reviewed``
is set by a person after reading the weights licence, the base-model terms and,
for speech models, the voice data terms. This script reports that flag and never
changes it. Needs network access; run it at setup or release time, not at runtime.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPDX = {"apache-2.0": "Apache-2.0", "mit": "MIT", "cc-by-4.0": "CC-BY-4.0", "bsd-3-clause": "BSD-3-Clause"}


def card(repo: str, revision: str) -> dict:
    url = f"https://huggingface.co/api/models/{repo}/revision/{revision}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "duplexai-license-check/0.1"}), timeout=30) as resp:
        return json.load(resp)


def main() -> int:
    records = yaml.safe_load((ROOT / "models" / "registry.yaml").read_text())["models"]
    failures = 0
    unreviewed = []
    print(f"{'model_id':<32} {'registry':<12} {'upstream':<12} result")
    for r in records:
        repo = r.get("source_repo") or ""
        if r.get("is_mock") or not repo or repo.startswith("github:") or r.get("model_revision") in (None, "unpinned"):
            if not r.get("is_mock") and r.get("enabled", True) and r.get("files"):
                print(f"{r['model_id']:<32} {r.get('license_weights', 'verify'):<12} {'(not on HF)':<12} skipped: check {r.get('license_url')} by hand")
            continue
        try:
            info = card(repo, r["model_revision"])
        except urllib.error.HTTPError as exc:
            print(f"{r['model_id']:<32} {r.get('license_weights', '?'):<12} {'-':<12} FAIL: revision not found upstream ({exc.code})")
            failures += 1
            continue
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"{r['model_id']:<32} {'-':<12} {'-':<12} FAIL: cannot reach Hugging Face ({exc})")
            failures += 1
            continue
        tag = next((t.split(":", 1)[1] for t in info.get("tags", []) if t.startswith("license:")), "none")
        upstream = SPDX.get(tag, tag)
        registry = r.get("license_weights", "verify")
        ok = registry == upstream
        failures += not ok
        print(f"{r['model_id']:<32} {registry:<12} {upstream:<12} {'ok' if ok else 'FAIL: registry and model card disagree'}")
        if r.get("enabled", True) and not r.get("commercial_use_reviewed"):
            unreviewed.append(r["model_id"])
    if unreviewed:
        print(f"\ncommercial_use_reviewed is false for {len(unreviewed)} enabled model(s): {', '.join(unreviewed)}")
        print("That is the expected state until a person has reviewed each licence for your intended use.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
