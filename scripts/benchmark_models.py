#!/usr/bin/env python3
"""Measure the locally hosted models of the active profile (spec §22.7).

Run inside the application image, where the private inference network is
reachable:

    make benchmark                      # -> scripts/benchmark_models.py

Reports P50 / P95 for each metric and writes
``models/evaluation/<capability>/results-<profile>.json``.

What this is and is not
-----------------------
* TTS and LLM numbers are real measurements of this machine and these weights.
* STT accuracy is measured on audio *synthesised by the local TTS model*. That
  makes the benchmark self-contained and repeatable, but synthetic speech is
  clean and accent-free. Treat WER here as a smoke test, not as accuracy on
  real microphones, accents or noise. Use a labelled recording set for that.
* Routing accuracy uses the small human-labelled set in
  ``models/evaluation/dialogue/routing.yaml``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from duplex_adapters import STTCallbacks, STTStreamConfig, TTSConfig
from duplex_core.config import REPO_ROOT, get_platform_config
from duplex_models import ModelGateway
from duplex_voice.foreground import ForegroundAgent, ForegroundContext, RouteChosen, SayDelta

DEMO_PERSONA = (
    "You are Duplex, the voice assistant inside the Halden Systems analyst workspace. "
    "The workspace shows quarterly revenue by customer segment and a library of company reports. "
    "You help an analyst understand the numbers, find things in the reports and schedule reviews."
)

SENTENCES = [
    "Hello, how can I help you today?",
    "Revenue declined mainly because enterprise renewals fell.",
    "I will look into that now and report back shortly.",
    "The enterprise renewal rate dropped from ninety two percent to seventy eight percent.",
    "Would you like me to schedule a review with the finance team on Friday?",
    "Two of the ten largest accounts did not renew in the third quarter.",
]


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def stats(values: list[float]) -> dict[str, Any]:
    return {"p50": pct(values, 50), "p95": pct(values, 95), "min": round(min(values), 1) if values else None,
            "max": round(max(values), 1) if values else None, "n": len(values)}


def normalize(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split()


def wer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)] / max(len(ref), 1)


def resample_24k_to_16k(pcm: bytes) -> bytes:
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    n_out = int(len(x) * 16000 / 24000)
    y = np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x)
    return y.astype("<i2").tobytes()


async def bench_tts(gateway: ModelGateway, runs: int) -> tuple[dict[str, Any], dict[str, bytes]]:
    tts = gateway.provider("tts")
    cfg = TTSConfig(voice=get_platform_config().voice.default_voice)
    first, rtf, audio_by_sentence = [], [], {}
    for run in range(runs):
        for sentence in SENTENCES:
            started = time.perf_counter()
            first_at = None
            chunks = []
            async for chunk in tts.synthesize(sentence, cfg, f"bench-{run}-{len(chunks)}-{hash(sentence)}"):
                if first_at is None:
                    first_at = time.perf_counter()
                chunks.append(chunk)
            total = time.perf_counter() - started
            pcm = b"".join(chunks)
            audio_s = len(pcm) / 2 / 24000
            if first_at is None or audio_s == 0:
                continue
            first.append((first_at - started) * 1000)
            rtf.append(total / audio_s)
            audio_by_sentence[sentence] = pcm
    return (
        {"model_id": tts.record.model_id, "streaming_mode": tts.record.streaming_mode, "first_audio_ms": stats(first),
         "real_time_factor": {"p50": round(statistics.median(rtf), 3) if rtf else None, "p95": pct(rtf, 95), "n": len(rtf)},
         "sentences": len(SENTENCES), "runs": runs},
        audio_by_sentence,
    )


async def bench_stt(gateway: ModelGateway, audio: dict[str, bytes]) -> dict[str, Any]:
    stt = gateway.provider("stt")
    latencies, rtfs, wers, first_partials, rows = [], [], [], [], []
    for reference, pcm24 in audio.items():
        pcm = resample_24k_to_16k(pcm24)
        audio_s = len(pcm) / 2 / 16000
        partial_at: list[float] = []

        async def on_partial(_text: str, partial_at=partial_at) -> None:
            if not partial_at:
                partial_at.append(time.perf_counter())

        stream = await stt.start_stream(STTStreamConfig(language="en"), STTCallbacks(on_partial=on_partial))
        started = time.perf_counter()
        step = 640
        for i in range(0, len(pcm), step):  # paced like a microphone so partials behave as they would live
            await stream.send_audio(pcm[i : i + step])
            await asyncio.sleep(0.02)
        end_of_speech = time.perf_counter()
        final = await stream.finish_turn()
        latency = time.perf_counter() - end_of_speech
        await stream.close()
        latencies.append(latency * 1000)
        rtfs.append(latency / audio_s)
        error = wer(reference, final.text)
        wers.append(error)
        if partial_at:
            first_partials.append((partial_at[0] - started) * 1000)
        rows.append({"reference": reference, "hypothesis": final.text, "wer": round(error, 3), "final_ms": int(latency * 1000)})
    return {
        "model_id": stt.record.model_id, "streaming_mode": stt.record.streaming_mode,
        "final_latency_ms": stats(latencies), "first_partial_ms": stats(first_partials),
        "real_time_factor_final": {"p50": round(statistics.median(rtfs), 3) if rtfs else None, "p95": pct(rtfs, 95)},
        "wer_mean": round(statistics.fmean(wers), 3) if wers else None,
        "test_audio": "synthetic (generated by the local TTS model); not representative of real microphones",
        "samples": rows,
    }


async def bench_voice_llm(gateway: ModelGateway) -> dict[str, Any]:
    agent = ForegroundAgent(gateway.provider("voice_llm"))
    cases = yaml.safe_load((REPO_ROOT / "models" / "evaluation" / "dialogue" / "routing.yaml").read_text())["cases"]
    first_route, first_say, total, correct, rows = [], [], [], 0, []
    for case in cases:
        ctx = ForegroundContext(
            user_text=case["say"], pages={"dashboard": "/", "reports": "/reports"}, app_context={"page": "/"}, persona=DEMO_PERSONA,
            active_tasks=[{"status": "running", "query": "Compare the last three quarterly reports", "constraints": []}] if case.get("active_task") else [],
        )
        started = time.perf_counter()
        route_at = say_at = None
        route = None
        say = ""
        async for event in agent.decide(ctx):
            if isinstance(event, RouteChosen) and route_at is None:
                route_at, route = time.perf_counter(), event.route.value
            elif isinstance(event, SayDelta):
                say_at = say_at or time.perf_counter()
                say += event.text
        elapsed = time.perf_counter() - started
        ok = route in case["expect"]
        correct += ok
        if route_at:
            first_route.append((route_at - started) * 1000)
        if say_at:
            first_say.append((say_at - started) * 1000)
        total.append(elapsed * 1000)
        rows.append({"say": case["say"], "expected": case["expect"], "route": route, "correct": ok, "reply": say[:160], "total_ms": int(elapsed * 1000)})
    return {
        "model_id": gateway.profile["voice_llm"], "route_decided_ms": stats(first_route), "first_speakable_text_ms": stats(first_say),
        "decision_total_ms": stats(total), "routing_accuracy": round(correct / len(cases), 3), "cases": len(cases),
        "label_source": "human-labelled, models/evaluation/dialogue/routing.yaml", "samples": rows,
    }


async def bench_reasoning_llm(gateway: ModelGateway) -> dict[str, Any]:
    from duplex_adapters import ChatMessage

    llm = gateway.provider("reasoning_llm")
    messages = [
        ChatMessage("system", "You are a careful analyst. Answer in three sentences."),
        ChatMessage("user", "Enterprise revenue fell from 6.42 to 5.14 million dollars over three quarters while the renewal rate "
                            "dropped from 92 to 78 percent. Explain the likely relationship."),
    ]
    first, rates = [], []
    for _ in range(2):
        started = time.perf_counter()
        first_at = None
        chars = 0
        async for delta in llm.stream_chat(messages, max_tokens=120, purpose="benchmark"):
            first_at = first_at or time.perf_counter()
            chars += len(delta)
        elapsed = time.perf_counter() - (first_at or started)
        first.append(((first_at or started) - started) * 1000)
        rates.append(chars / 4 / elapsed if elapsed > 0 else 0)  # ~4 characters per token
    return {"model_id": llm.record.model_id, "first_token_ms": stats(first),
            "approx_tokens_per_s": round(statistics.fmean(rates), 1), "note": "tokens estimated as characters / 4"}


async def bench_retrieval(gateway: ModelGateway) -> dict[str, Any]:
    emb, rer = gateway.provider("embeddings"), gateway.provider("reranker")
    texts = SENTENCES + SENTENCES[:2]
    e_lat, r_lat = [], []
    dim = None
    for _ in range(3):
        t = time.perf_counter()
        vectors = await emb.embed(texts)
        e_lat.append((time.perf_counter() - t) * 1000)
        dim = len(vectors[0])
        t = time.perf_counter()
        hits = await rer.rerank("why did enterprise revenue decline", texts, 3)
        r_lat.append((time.perf_counter() - t) * 1000)
    return {
        "embeddings": {"model_id": emb.record.model_id, "dimension": dim, "batch_of_8_ms": stats(e_lat)},
        "reranker": {"model_id": rer.record.model_id, "eight_documents_ms": stats(r_lat), "top_hit": texts[hits[0].index] if hits else None},
    }


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=2, help="TTS passes over the sentence set")
    ap.add_argument("--only", nargs="*", choices=["tts", "stt", "voice_llm", "reasoning_llm", "retrieval"])
    ap.add_argument("--out", default=os.environ.get("DUPLEX_BENCH_OUT", ""), help="directory for result files (default: print only)")
    args = ap.parse_args()
    gateway = ModelGateway.load()
    want = set(args.only or ["tts", "stt", "voice_llm", "reasoning_llm", "retrieval"])
    health = await gateway.health()
    down = [h.model_id for h in health if not h.healthy]
    report: dict[str, Any] = {
        "profile": gateway.profile_name, "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu_count": os.cpu_count(), "uses_mock_models": any(gateway.records[m].is_mock for m in gateway.profile.values()),
    }
    if down:
        print(f"not ready: {', '.join(down)}. Start the model servers first (make up).", file=sys.stderr)
        return 1
    audio: dict[str, bytes] = {}
    if want & {"tts", "stt"}:
        report["tts"], audio = await bench_tts(gateway, args.runs)
    if "stt" in want:
        report["stt"] = await bench_stt(gateway, audio)
    if "voice_llm" in want:
        report["voice_llm"] = await bench_voice_llm(gateway)
    if "reasoning_llm" in want:
        report["reasoning_llm"] = await bench_reasoning_llm(gateway)
    if "retrieval" in want:
        report["retrieval"] = await bench_retrieval(gateway)
    await gateway.close()
    print("DUPLEX_BENCH_RESULT=" + json.dumps(report))
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"results-{gateway.profile_name}.json").write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
