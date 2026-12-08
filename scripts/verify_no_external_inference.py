#!/usr/bin/env python3
"""`make verify-egress`: verify that inference cannot leave the deployment (spec §22.8).

Static checks (always run)
  1. the shipped configuration is local-only and every profile resolves to local adapters;
  2. every inference endpoint is an internal host;
  3. the compose file keeps model servers on an `internal: true` network with no published ports,
     with weights mounted read-only and hub downloads disabled.

Live checks (run when the stack is up)
  4. each running model container is attached only to the internal inference network;
  5. a probe container on that network cannot reach the internet (TCP and DNS);
  6. each model server and the Reasoning Agent are asked, from inside their own
     containers, to open an outbound connection, and must fail.

Exit code 0 only if every check that ran passed. Live checks that cannot run are
reported as SKIPPED, never as passed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MODEL_SERVICES = ("llm-voice", "llm-reasoning", "embeddings", "reranker", "stt", "tts")
PROJECT = "duplexai"
results: list[tuple[str, str, str]] = []


def record(status: str, name: str, detail: str = "") -> None:
    results.append((status, name, detail))
    print(f"  [{status:<7}] {name}" + (f": {detail}" if detail else ""))


def sh(cmd: list[str], timeout: int = 40) -> tuple[int, str]:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.returncode, (out.stdout + out.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as exc:
        return 127, str(exc)


def static_checks() -> None:
    print("Static configuration")
    from duplex_contracts.providers import ConfigurationError
    from duplex_core.config import load_platform_config
    from duplex_models import ModelGateway, load_registry

    cfg = load_platform_config(ROOT / "infra" / "config" / "platform.yaml")
    d = cfg.deployment
    flags = {"external_model_apis": d.external_model_apis, "runtime_model_downloads": d.runtime_model_downloads,
             "external_telemetry": d.external_telemetry, "hosted_fallbacks": d.hosted_fallbacks}
    on = [k for k, v in flags.items() if v]
    record("FAIL" if on else "PASS", "deployment policy is local-only", f"enabled: {', '.join(on)}" if on else "all four switches are off")
    try:
        cfg.validate_local_only()
        record("PASS", "inference endpoints are internal hosts", ", ".join(f"{k}={v.endpoint}" for k, v in cfg.inference.items()))
    except ConfigurationError as exc:
        record("FAIL", "inference endpoints are internal hosts", exc.message)
    registry = load_registry(ROOT / "models" / "registry.yaml")
    for profile in cfg.profiles:
        try:
            gateway = ModelGateway(registry, cfg, profile)
            hosted = [a for a in gateway.adapters_in_use().values() if a.startswith("hosted:")]
            record("FAIL" if hosted else "PASS", f"profile '{profile}' uses local adapters only", ", ".join(sorted(set(gateway.adapters_in_use().values()))))
        except ConfigurationError as exc:
            record("FAIL", f"profile '{profile}' uses local adapters only", exc.message)
    # The validator itself must reject a hosted endpoint, otherwise the checks above prove nothing.
    probe = load_platform_config(ROOT / "infra" / "config" / "platform.yaml")
    probe.inference["voice_llm"].endpoint = "https://api.openai.com/v1"
    try:
        probe.validate_local_only()
        record("FAIL", "validator rejects a hosted endpoint", "accepted https://api.openai.com/v1")
    except ConfigurationError:
        record("PASS", "validator rejects a hosted endpoint")

    compose = yaml.safe_load((ROOT / "infra" / "docker" / "compose.yaml").read_text())
    internal = compose["networks"].get("inference", {}).get("internal") is True
    record("PASS" if internal else "FAIL", "compose: inference network is internal")
    bad = [s for s in MODEL_SERVICES if compose["services"][s].get("networks") != ["inference"] or compose["services"][s].get("ports")]
    record("FAIL" if bad else "PASS", "compose: model servers are only on the inference network, no published ports", ", ".join(bad))
    rw = [s for s in MODEL_SERVICES if not any(str(v).endswith(":/models:ro") for v in compose["services"][s].get("volumes", []))]
    record("FAIL" if rw else "PASS", "compose: weights are mounted read-only", ", ".join(rw))
    dockerfile = (ROOT / "infra" / "docker" / "python.Dockerfile").read_text()
    record("PASS" if "HF_HUB_OFFLINE=1" in dockerfile else "FAIL", "images disable hub downloads (HF_HUB_OFFLINE=1)")


def live_checks() -> None:
    print("\nRunning stack")
    code, out = sh(["docker", "ps", "--filter", f"label=com.docker.compose.project={PROJECT}", "--format", "{{.Names}}"])
    names = out.split() if code == 0 else []
    running = {s: f"{PROJECT}-{s}-1" for s in MODEL_SERVICES if f"{PROJECT}-{s}-1" in names}
    if not running:
        record("SKIPPED", "live checks", "no model containers are running (start them with `make up`)")
        return
    for service, container in running.items():
        code, out = sh(["docker", "inspect", "-f", "{{json .NetworkSettings.Networks}}", container])
        networks = sorted(json.loads(out)) if code == 0 else []
        ok = networks == [f"{PROJECT}_inference"]
        record("PASS" if ok else "FAIL", f"{service} is attached only to the inference network", ", ".join(networks))
        code, out = sh(["docker", "inspect", "-f", "{{json .HostConfig.PortBindings}}", container])
        record("PASS" if out in ("{}", "null") else "FAIL", f"{service} publishes no ports", "" if out in ("{}", "null") else out)

    image = "duplexai/app:dev"
    probe = (
        "import socket,sys\n"
        "def tcp(h,p):\n"
        "    try:\n        socket.create_connection((h,p),timeout=4).close(); return True\n    except OSError: return False\n"
        "def dns(n):\n"
        "    try:\n        socket.setdefaulttimeout(4); socket.gethostbyname(n); return True\n    except OSError: return False\n"
        "r={'tcp_1.1.1.1:443':tcp('1.1.1.1',443),'tcp_8.8.8.8:53':tcp('8.8.8.8',53),'dns_huggingface.co':dns('huggingface.co'),'dns_api.openai.com':dns('api.openai.com')}\n"
        "print(r); sys.exit(1 if any(r.values()) else 0)\n"
    )
    code, out = sh(["docker", "run", "--rm", "--network", f"{PROJECT}_inference", "--entrypoint", "python", image, "-c", probe], timeout=60)
    if code in (125, 127):
        record("SKIPPED", "probe on the inference network cannot reach the internet", out[:160])
    else:
        record("PASS" if code == 0 else "FAIL", "probe on the inference network cannot reach the internet", out.splitlines()[-1][:200] if out else "")

    # From inside the real containers. The Python services can run the same probe; llama.cpp images have curl.
    for service in ("stt", "tts"):
        if service in running:
            code, out = sh(["docker", "exec", running[service], "python", "-c", probe], timeout=60)
            record("PASS" if code == 0 else "FAIL", f"{service} container has no outbound route", out.splitlines()[-1][:200] if out else "")
    for service in ("llm-voice", "llm-reasoning", "embeddings", "reranker"):
        if service in running:
            code, out = sh(["docker", "exec", running[service], "curl", "-s", "-m", "5", "-o", "/dev/null", "https://huggingface.co"], timeout=30)
            record("PASS" if code != 0 else "FAIL", f"{service} container has no outbound route", f"curl exit {code}")
    agent = f"{PROJECT}-reasoning-agent-1"
    if agent in names:
        code, out = sh(["docker", "exec", agent, "python", "-c", probe], timeout=60)
        record("PASS" if code == 0 else "FAIL", "reasoning-agent container has no outbound route", out.splitlines()[-1][:200] if out else "")


def main() -> int:
    static_checks()
    if "--static" not in sys.argv:
        live_checks()
    failed = [r for r in results if r[0] == "FAIL"]
    skipped = [r for r in results if r[0] == "SKIPPED"]
    print(f"\n{len(results) - len(failed) - len(skipped)} passed, {len(failed)} failed, {len(skipped)} skipped")
    if skipped:
        print("Skipped checks were not verified. Start the stack and run again to cover them.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
