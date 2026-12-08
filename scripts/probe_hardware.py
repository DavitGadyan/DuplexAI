#!/usr/bin/env python3
"""`make doctor`: check host prerequisites and probe hardware (spec §22.5).

Reports CPU, RAM, disk, Docker, and any NVIDIA GPU with its VRAM, then
recommends a hardware profile. It measures nothing about model fit: whether a
model set fits in VRAM is only known after loading it (`make benchmark`).
Stdlib only, so it runs before any dependency is installed.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OK, WARN, FAIL = "ok  ", "warn", "FAIL"
problems = 0


def run(cmd: list[str], timeout: int = 15) -> str | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout.strip() if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def line(status: str, name: str, detail: str) -> None:
    global problems
    if status == FAIL:
        problems += 1
    print(f"  [{status}] {name:<26} {detail}")


def ram_gb() -> float:
    if sys.platform == "darwin":
        out = run(["sysctl", "-n", "hw.memsize"])
        return int(out) / 2**30 if out else 0.0
    try:
        for row in Path("/proc/meminfo").read_text().splitlines():
            if row.startswith("MemTotal:"):
                return int(row.split()[1]) / 2**20
    except OSError:
        pass
    return 0.0


def gpus() -> list[dict]:
    out = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"])
    found = []
    for row in (out or "").splitlines():
        parts = [p.strip() for p in row.split(",")]
        if len(parts) == 4:
            found.append({"name": parts[0], "vram_mb": int(float(parts[1])), "used_mb": int(float(parts[2])), "driver": parts[3]})
    return found


def main() -> int:
    print("Host")
    line(OK, "platform", f"{platform.system()} {platform.release()} {platform.machine()}")
    cores = os.cpu_count() or 0
    line(OK if cores >= 8 else WARN, "cpu cores", f"{cores}" + ("" if cores >= 8 else "  (CPU inference will be slow)"))
    mem = ram_gb()
    line(OK if mem >= 30 else WARN if mem >= 15 else FAIL, "ram", f"{mem:.0f} GB" + ("" if mem >= 30 else "  (16 GB runs the cpu-dev profile with little headroom)"))
    free = shutil.disk_usage(ROOT).free / 2**30
    line(OK if free >= 30 else WARN, "disk free", f"{free:.0f} GB")

    print("\nContainers")
    docker = run(["docker", "version", "--format", "{{.Server.Version}}"])
    line(OK if docker else FAIL, "docker engine", docker or "not running or not installed")
    compose = run(["docker", "compose", "version", "--short"])
    line(OK if compose else FAIL, "docker compose", compose or "plugin not found")
    info = run(["docker", "info", "--format", "{{json .}}"])
    docker_mem = 0.0
    nvidia_runtime = False
    if info:
        data = json.loads(info)
        docker_mem = data.get("MemTotal", 0) / 2**30
        nvidia_runtime = "nvidia" in (data.get("Runtimes") or {})
        line(OK if docker_mem >= 9 else WARN, "memory for containers", f"{docker_mem:.1f} GB" + ("" if docker_mem >= 9 else "  (raise the Docker memory limit)"))

    print("\nGPU")
    found = gpus()
    if not found:
        line(WARN, "nvidia gpu", "none detected: use the cpu-dev profile")
    for gpu in found:
        line(OK, gpu["name"], f"{gpu['vram_mb'] / 1024:.1f} GB VRAM, {gpu['used_mb']} MB in use, driver {gpu['driver']}")
    if found:
        line(OK if nvidia_runtime else FAIL, "nvidia container runtime", "available" if nvidia_runtime else "missing: install the NVIDIA Container Toolkit")

    vram = max((g["vram_mb"] for g in found), default=0) / 1024
    profile = "gpu-24g" if vram >= 22 else "gpu-16g" if vram >= 14 else "cpu-dev"
    print("\nProject")
    line(OK if (ROOT / ".env").exists() else WARN, ".env", "present" if (ROOT / ".env").exists() else "missing: run `make init`")
    # The lock file is in git, so it says nothing about this host: look for the weight files themselves.
    weights = Path(os.environ.get("DUPLEX_MODELS_DIR") or ROOT / "models" / "weights")
    count = sum(1 for f in weights.rglob("*") if f.is_file() and f.suffix in (".gguf", ".onnx", ".bin")) if weights.is_dir() else 0
    line(OK if count else WARN, "model weights",
         f"{count} weight file(s) in {weights}; run `make verify-models PROFILE={profile}` to check them" if count
         else f"none downloaded: run `make setup-models PROFILE={profile} ACCEPT=1`")

    print(f"\nRecommended profile: {profile}")
    if profile.startswith("gpu"):
        print(f"  make setup-models PROFILE={profile} ACCEPT=1 && make up-gpu PROFILE={profile} && make seed PROFILE={profile} && make benchmark PROFILE={profile}")
        print("  The GPU profiles were written without a GPU to test on. `make benchmark` is their first real measurement;")
        print("  watch `nvidia-smi` for peak VRAM while it runs.")
    else:
        print("  make setup-models PROFILE=cpu-dev ACCEPT=1 && make up && make seed")
    if 0 < vram < 14:
        print(f"  Note: {vram:.0f} GB of VRAM is below the smallest GPU profile (gpu-16g).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
