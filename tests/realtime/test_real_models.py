"""End-to-end with real, locally hosted models (``make up PROFILE=... && make seed && make e2e``).

Spoken WAV fixtures are streamed over the WebSocket at microphone pace. Nothing
is mocked: Silero VAD, faster-whisper, the Qwen3 dialogue model, Kokoro, the
separate Reasoning Agent with its own Qwen3 model, BGE-M3 retrieval and
reranking, all on the private inference network.

Assertions check behaviour, not wording, because model output varies. Timeouts
are generous: on a CPU-only laptop a spoken reply takes several seconds and a
background answer can take a few minutes.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import wave
from pathlib import Path

import pytest

pytestmark = pytest.mark.realmodels

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
TASK_TIMEOUT = float(os.environ.get("DUPLEX_E2E_TASK_TIMEOUT", "420"))
REPLY_TIMEOUT = float(os.environ.get("DUPLEX_E2E_REPLY_TIMEOUT", "120"))
SILENCE_1S = b"\x00" * 32000


def pcm(name: str) -> bytes:
    with wave.open(str(FIXTURES / f"{name}.wav"), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        return w.readframes(w.getnframes())


@pytest.fixture
async def real(client):
    providers = await client.list_providers(health=True)
    if any(m["is_mock"] and m["active_as"] for m in providers["models"]):
        pytest.skip(f"profile '{providers['profile']}' uses mock models; start real ones with `make up PROFILE=cpu-dev`")
    down = [h["model_id"] for h in providers["health"] if not h["healthy"]]
    if down:
        pytest.skip(f"model servers not ready: {down}")
    return providers


def words(text: str) -> set[str]:
    return set(re.sub(r"[^a-z ]", " ", text.lower()).split())


async def test_spoken_question_gets_a_spoken_answer(client, session, real, capsys):
    s = await session("cascaded")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.start_audio()
        await rt.stream_pcm(pcm("hello"))
        await rt.stream_pcm(SILENCE_1S + SILENCE_1S)
        final = await rt.wait_for("transcript.final", timeout=60)
        heard = final["payload"]["text"]
        assert {"hello", "hear"} & words(heard), f"transcript was: {heard!r}"
        done = await rt.wait_for("agent.response.completed", timeout=REPLY_TIMEOUT)
        assert done["payload"]["status"] == "completed" and len(done["payload"]["text"]) > 3
        assert done["payload"]["route"] in ("answer", "clarify")
        audio_s = sum(len(p) for _, _, p in rt.audio) / 2 / 24000
        assert audio_s > 0.3, "the reply must be audible"
        assert "audio.output.started" in rt.types() and "audio.output.ended" in rt.types()
        metrics = done["payload"]["metrics"]
        with capsys.disabled():
            print(f"\n[real-models:{real['profile']}] heard={heard!r} reply={done['payload']['text']!r}")
            print(f"  stt_final={final['payload']['stt_latency_ms']} ms  llm_first_token={metrics['llm_first_token_ms']} ms  "
                  f"time_to_first_audio={metrics['time_to_first_audio_ms']} ms  reply_audio={audio_s:.1f} s  partials={len(rt.of('transcript.partial'))}")


async def test_barge_in_with_real_speech_stops_playback(client, session, real, capsys):
    s = await session("cascaded")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.start_audio()
        await rt.send_text("Please count slowly from one to twenty, saying each number as a word.")
        started = await rt.wait_for("audio.output.started", timeout=REPLY_TIMEOUT)
        generation = started["payload"]["generation_id"]
        await asyncio.sleep(1.0)
        await rt.stream_pcm(pcm("interrupt"))
        cancelled = await rt.wait_for("audio.output.cancelled", timeout=30)
        assert cancelled["payload"]["reason"] == "barge_in" and cancelled["payload"]["generation_id"] == generation
        frames_at_cancel = len(rt.audio)
        await rt.stream_pcm(SILENCE_1S + SILENCE_1S)
        interrupted = await rt.wait_for("agent.interrupted", timeout=30)
        final = await rt.wait_for("transcript.final", after=cancelled["sequence"], timeout=60)
        assert {"stop", "wait", "question"} & words(final["payload"]["text"]), f"transcript was: {final['payload']['text']!r}"
        await rt.wait_for("agent.response.completed", where=lambda e: e["payload"]["status"] == "completed", after=cancelled["sequence"], timeout=REPLY_TIMEOUT)
        # Nothing from the cancelled response was accepted after the cancel event.
        assert all(g > generation for g, _, _ in rt.audio[frames_at_cancel:])
        statuses = [e["payload"]["status"] for e in rt.of("agent.response.completed")]
        assert statuses[0] == "interrupted" and statuses[-1] == "completed"
        with capsys.disabled():
            print(f"\n[real-models] barge-in: played {interrupted['payload']['played_ms']} ms, kept {interrupted['payload']['spoken_text']!r}; "
                  f"stale frames dropped client-side: {rt.stale_audio_dropped}")


async def test_delegated_research_with_local_rag_while_the_voice_stays_responsive(client, session, real, capsys):
    s = await session("hybrid")
    async with client.connect(s) as rt:
        await rt.wait_for("session.connected")
        await rt.start_audio()
        await rt.stream_pcm(pcm("compare"))
        await rt.stream_pcm(SILENCE_1S + SILENCE_1S)
        final = await rt.wait_for("transcript.final", timeout=60)
        assert {"quarterly", "reports", "revenue"} & words(final["payload"]["text"])
        delegate = await rt.wait_for("agent.delegate", timeout=REPLY_TIMEOUT)
        ack = await rt.wait_for("agent.response.completed", timeout=REPLY_TIMEOUT)
        assert ack["payload"]["route"] == "delegate"

        # The user keeps talking while the Reasoning Agent works.
        await rt.send_text("By the way, hello. Can you still hear me?")
        quick = await rt.wait_for(
            "agent.response.completed", after=ack["sequence"], timeout=REPLY_TIMEOUT,
            where=lambda e: e["payload"]["route"] in ("answer", "clarify") and e["payload"]["status"] == "completed",
        )

        completed = await rt.wait_for("task.completed", timeout=TASK_TIMEOUT)
        assert completed["task_id"] == delegate["payload"]["task_id"]
        result = completed["payload"]["result"]
        assert len(result["answer"]) > 40 and result["key_findings"]
        cited = {c["source_id"] for c in result["citations"]}
        corpus = {"q1-fy2026-report", "q2-fy2026-report", "q3-fy2026-report", "enterprise-pricing-memo", "customer-success-review"}
        assert cited and cited <= corpus, f"citations must come from retrieved local documents: {cited}"
        assert "enterprise" in json.dumps(result).lower()
        tools = {e["payload"]["tool_name"] for e in rt.of("tool.completed")}
        assert "reports.search" in tools

        spoken = await rt.wait_for("agent.response.started", where=lambda e: e["payload"]["reason"] == "task_result", after=completed["sequence"], timeout=REPLY_TIMEOUT)
        summary = await rt.wait_for("agent.response.completed", after=spoken["sequence"], timeout=REPLY_TIMEOUT)
        assert len(summary["payload"]["text"]) > 20
        assert "ui.show_card" in {e["payload"]["action"]["name"] for e in rt.of("agent.action")}
        with capsys.disabled():
            print(f"\n[real-models] delegated: {delegate['payload']['query']!r}")
            print(f"  quick reply while working (seq {quick['sequence']} < task seq {completed['sequence']}): {quick['payload']['text']!r}")
            print(f"  task took {completed['payload']['duration_ms']} ms; tools={sorted(tools)}; cited={sorted(cited)}")
            print(f"  answer: {result['answer'][:300]!r}")
            print(f"  spoken summary: {summary['payload']['text']!r}")
        assert quick["sequence"] < completed["sequence"], "the foreground reply must not wait for the background task"
