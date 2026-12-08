#!/usr/bin/env python3
"""Download pinned model weights for a hardware profile (spec §22.1, §23.1 #12).

This is the *only* place weights are downloaded. Nothing is fetched when the
application starts. The script:

1. lists every model the profile needs with its licence and size;
2. refuses to continue unless ``--accept-licenses`` is passed;
3. downloads each file from its pinned revision, resuming partial downloads;
4. verifies size and SHA-256, and writes ``models/registry.lock.json``.

Files whose upstream does not publish a digest are hashed on first download; the
recorded digest must match on every later run.

    uv run python scripts/setup_models.py --profile cpu-dev            # show the plan
    uv run python scripts/setup_models.py --profile cpu-dev --accept-licenses
    uv run python scripts/setup_models.py --profile cpu-dev --verify-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "models" / "registry.yaml"
PLATFORM = ROOT / "infra" / "config" / "platform.yaml"
LOCK = ROOT / "models" / "registry.lock.json"
CHUNK = 1 << 20


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} GB"


def file_url(record: dict, f: dict) -> str:
    if f.get("url"):
        return f["url"]
    repo = record["source_repo"]
    return f"https://huggingface.co/{repo}/resolve/{record['model_revision']}/{f['name']}"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, expected_size: int | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, 6):
        have = part.stat().st_size if part.exists() else 0
        if expected_size and have == expected_size:
            break
        req = urllib.request.Request(url, headers={"User-Agent": "duplexai-setup/0.1"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                if have and resp.status != 206:
                    have = 0  # server ignored the range: start over
                total = expected_size or (have + int(resp.headers.get("Content-Length", 0)))
                last = time.monotonic()
                with part.open("ab" if have else "wb") as out:
                    while chunk := resp.read(CHUNK):
                        out.write(chunk)
                        have += len(chunk)
                        if time.monotonic() - last > 15:
                            last = time.monotonic()
                            pct = f"{have / total * 100:5.1f}%" if total else ""
                            print(f"      {human(have)} / {human(total)} {pct}", flush=True)
            if not expected_size or part.stat().st_size >= expected_size:
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            print(f"      attempt {attempt} interrupted ({exc}); resuming", flush=True)
            time.sleep(min(2 * attempt, 10))
    else:
        raise SystemExit(f"failed to download {url}")
    part.replace(dest)


def select(registry: list[dict], profile: dict, model_ids: list[str] | None) -> list[dict]:
    wanted = set(model_ids) if model_ids else set(profile.values())
    by_id = {r["model_id"]: r for r in registry}
    missing = wanted - set(by_id)
    if missing:
        raise SystemExit(f"unknown model ids: {', '.join(sorted(missing))}")
    return [by_id[m] for m in sorted(wanted) if by_id[m].get("files")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default="cpu-dev", help="hardware profile from infra/config/platform.yaml")
    ap.add_argument("--models", nargs="*", help="download only these model ids instead of a whole profile")
    ap.add_argument("--dest", default=str(ROOT / "models" / "weights"))
    ap.add_argument("--accept-licenses", action="store_true", help="confirm you have read and accept each model licence")
    ap.add_argument("--verify-only", action="store_true", help="check existing files against the registry and lock; download nothing")
    args = ap.parse_args()

    registry = yaml.safe_load(REGISTRY.read_text())["models"]
    profiles = yaml.safe_load(PLATFORM.read_text())["profiles"]
    if args.profile not in profiles:
        raise SystemExit(f"unknown profile '{args.profile}'. Available: {', '.join(sorted(profiles))}")
    records = select(registry, profiles[args.profile], args.models)
    dest = Path(args.dest)
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}

    total = sum(f["size"] for r in records for f in r["files"])
    print(f"Profile '{args.profile}': {len(records)} model(s), {human(total)} in total\n")
    for r in records:
        size = sum(f["size"] for f in r["files"])
        print(f"  {r['model_id']:<32} {human(size):>9}   weights: {r.get('license_weights', 'verify'):<12} code: {r.get('license_code', 'verify')}")
        print(f"  {'':<32} {r.get('license_url', '')}")
    print()

    if not args.verify_only and not args.accept_licenses:
        print("Nothing was downloaded. Read the licences above, then re-run with --accept-licenses.")
        print("Licence identifiers come from the upstream model cards; they are not legal advice,")
        print("and commercial_use_reviewed stays false in the registry until a person reviews each model.")
        return 2

    failures = 0
    for r in records:
        base = dest / r["weights_path"]
        entry = lock.setdefault(r["model_id"], {"model_revision": r["model_revision"], "files": {}})
        if entry.get("model_revision") != r["model_revision"]:
            entry.update({"model_revision": r["model_revision"], "files": {}})
        print(f"[{r['model_id']}] revision {r['model_revision'][:12]}")
        for f in r["files"]:
            path = base / f["name"]
            pinned = f.get("sha256") or entry["files"].get(f["name"], {}).get("sha256")
            if not path.exists():
                if args.verify_only:
                    print(f"   MISSING  {f['name']}")
                    failures += 1
                    continue
                print(f"   fetching {f['name']} ({human(f['size'])})", flush=True)
                download(file_url(r, f), path, f.get("size"))
            size = path.stat().st_size
            if f.get("size") and size != f["size"]:
                print(f"   SIZE MISMATCH {f['name']}: got {size}, registry says {f['size']}")
                failures += 1
                continue
            digest = sha256_of(path)
            if pinned and digest != pinned:
                print(f"   CHECKSUM MISMATCH {f['name']}: got {digest}, pinned {pinned}")
                failures += 1
                continue
            source = "registry" if f.get("sha256") else ("lock" if pinned else "computed_on_first_download")
            entry["files"][f["name"]] = {"sha256": digest, "size": size, "sha256_source": source}
            print(f"   ok       {f['name']}  sha256:{digest[:16]}…  ({source})")
        entry["verified_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        entry["licenses_accepted"] = bool(entry.get("licenses_accepted") or args.accept_licenses)

    LOCK.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    if failures:
        print(f"\n{failures} file(s) failed verification.")
        return 1
    print(f"\nAll files verified. Lock written to {LOCK.relative_to(ROOT)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
