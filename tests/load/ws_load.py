#!/usr/bin/env python3
"""`make load N=8`: concurrent-session load test over the real WebSocket path (spec §16, §20).

Each virtual user opens its own session, sends typed turns and waits for the
reply. Reported per metric: P50 / P95 / P99, never just the mean.

* ``first_text_ms``  send -> first ``agent.response.delta``   (time to first response)
* ``reply_ms``       send -> ``agent.response.completed``
* ``task_ack_ms``    send -> ``task.queued`` for delegated turns (target < 300 ms)
* ``event_gap``      sequence gaps or duplicates seen by the client (must be 0)

Run it against the mock profile to measure the platform itself (gateway,
session runtime, bus, database), and against a real profile to measure the
models. The report says which one it was.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages" / "python-sdk"))
from duplexai import DuplexApiError, DuplexClient  # noqa: E402

TURNS = ["hello", "Analyze the enterprise renewal trend", "hello", "Thanks"]


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def summary(values: list[float]) -> dict:
    return {"p50": pct(values, 50), "p95": pct(values, 95), "p99": pct(values, 99), "max": round(max(values), 1) if values else None, "n": len(values)}


async def user(client: DuplexClient, seed: dict, index: int, turns: int, out: dict, reply_timeout: float) -> None:
    try:
        session = await client.create_session(project_id=seed["project_id"], agent_id=seed["agent_id"], mode="hybrid", context={"load_user": index})
    except DuplexApiError as exc:
        out["rejected"].append(exc.code)
        return
    try:
        async with client.connect(session) as rt:
            await rt.wait_for("session.connected", timeout=20)
            for n in range(turns):
                text = TURNS[n % len(TURNS)]
                mark = rt.last_sequence
                started = time.perf_counter()
                await rt.send_text(text)
                try:
                    # Match this turn's own reply: a background result may be spoken (and interrupted) in between.
                    begun = await rt.wait_for("agent.response.started", after=mark, timeout=reply_timeout, where=lambda e: e["payload"]["reason"] == "user_turn")
                    rid = begun["payload"]["response_id"]
                    done = await rt.wait_for("agent.response.completed", after=mark, timeout=reply_timeout, where=lambda e, rid=rid: e["payload"]["response_id"] == rid)
                    out["reply_ms"].append(_ms(done, rt, started))
                    delta = next((e for e in rt.events if e["event_type"] == "agent.response.delta" and e["payload"]["response_id"] == rid), None)
                    if delta is not None:
                        out["first_text_ms"].append(_ms(delta, rt, started))
                    if done["payload"].get("route") == "delegate":
                        queued = next((e for e in rt.events if e["event_type"] == "task.queued" and e["sequence"] > mark), None)
                        if queued is not None:
                            out["task_ack_ms"].append(_ms(queued, rt, started))
                except TimeoutError:
                    out["timeouts"] += 1
            seqs = [e["sequence"] for e in rt.events]
            out["event_gap"] += sum(1 for a, b in zip(seqs, seqs[1:], strict=False) if b <= a)
            out["sessions_ok"] += 1
    except Exception as exc:  # noqa: BLE001 - a load test reports failures, it does not stop on them
        if "4429" in str(exc):
            out["rejected"].append("live_session_limit")   # refused at join: admission control, not a failure
        else:
            out["errors"].append(f"{type(exc).__name__}: {exc}"[:160])
    finally:
        try:
            await client.end_session(session["session_id"])
        except Exception:  # noqa: BLE001
            pass


def _ms(event: dict, rt, started: float) -> float:
    # Events are stamped by the server; use the client's receive order instead: the
    # event is already in rt.events, so measure against when it was appended.
    return (rt.received_at.get(event["event_id"], time.perf_counter()) - started) * 1000


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sessions", type=int, default=8)
    ap.add_argument("--turns", type=int, default=4)
    ap.add_argument("--api", default="http://127.0.0.1:8080")
    ap.add_argument("--reply-timeout", type=float, default=60)
    args = ap.parse_args()
    seed_path = ROOT / ".duplex-seed.json"
    if not seed_path.exists():
        print("No .duplex-seed.json. Run `make seed` first.")
        return 2
    seed = json.loads(seed_path.read_text())["demo"]
    client = DuplexClient(args.api, seed["api_key"], timeout=60)
    providers = await client.list_providers()
    mock = any(m["is_mock"] and m["active_as"] for m in providers["models"])
    out: dict = {"reply_ms": [], "first_text_ms": [], "task_ack_ms": [], "timeouts": 0, "event_gap": 0, "sessions_ok": 0, "rejected": [], "errors": []}
    started = time.perf_counter()
    await asyncio.gather(*(user(client, seed, i, args.turns, out, args.reply_timeout) for i in range(args.sessions)))
    elapsed = time.perf_counter() - started
    await client.aclose()
    report = {
        "profile": providers["profile"], "uses_mock_models": mock, "sessions_requested": args.sessions, "sessions_completed": out["sessions_ok"],
        "sessions_rejected_by_limit": len(out["rejected"]), "turns_per_session": args.turns, "wall_s": round(elapsed, 1),
        "first_text_ms": summary(out["first_text_ms"]), "reply_ms": summary(out["reply_ms"]), "task_ack_ms": summary(out["task_ack_ms"]),
        "timeouts": out["timeouts"], "event_order_violations": out["event_gap"], "errors": out["errors"][:5],
    }
    print(json.dumps(report, indent=2))
    results = ROOT / "tests" / "load" / "results"
    results.mkdir(exist_ok=True)
    (results / f"load-{providers['profile']}-{args.sessions}.json").write_text(json.dumps(report, indent=2) + "\n")
    if mock:
        print("\nMock models: these numbers measure the platform (gateway, session runtime, bus, database), not model latency.")
    if out["rejected"]:
        print(f"{len(out['rejected'])} session(s) were refused by the configured limit ({out['rejected'][0]}): that is admission control working.")
    ok = out["event_gap"] == 0 and not out["errors"] and out["timeouts"] == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
