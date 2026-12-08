"""In-process test harness: a real session wired to mock adapters, an in-memory
bus, KV and store. No containers, no network, no weights.

The session code under test is exactly what runs in the gateway. Only the ports
(transport, store, bus, KV, model adapters) are replaced.
"""

from __future__ import annotations

import asyncio
import math
import struct
from dataclasses import dataclass, field
from typing import Any

from duplex_contracts.envelope import EventEnvelope
from duplex_contracts.session import SessionMode
from duplex_contracts.ws import AudioStart, AudioStop, TextInput, decode_audio_out
from duplex_core.bus import InMemoryBus
from duplex_core.config import REPO_ROOT, PlatformConfig, load_platform_config
from duplex_core.kv import InMemoryKV
from duplex_models import ModelGateway, VoicePriority, load_registry
from duplex_sessions.events import SessionEventLog, SessionIdentity
from duplex_sessions.store import InMemorySessionStore
from duplex_voice.base import AgentRuntimeConfig, SessionContext, SessionDeps

FRAME_MS = 20
FRAME_SAMPLES = 16000 * FRAME_MS // 1000


def tone(ms: int, amplitude: int = 8000, freq: int = 200) -> list[bytes]:
    """Loud PCM16 frames the mock (energy) VAD treats as speech."""
    frames = []
    for n in range(ms // FRAME_MS):
        frames.append(
            struct.pack(
                f"<{FRAME_SAMPLES}h",
                *(int(amplitude * math.sin(2 * math.pi * freq * (n * FRAME_SAMPLES + i) / 16000)) for i in range(FRAME_SAMPLES)),
            )
        )
    return frames


def silence(ms: int) -> list[bytes]:
    return [b"\x00\x00" * FRAME_SAMPLES for _ in range(ms // FRAME_MS)]


@dataclass
class RecordingTransport:
    events: list[EventEnvelope] = field(default_factory=list)
    audio: list[tuple[int, int, bytes]] = field(default_factory=list)
    closed: tuple[int, str] | None = None
    _waiters: list[tuple[Any, asyncio.Future]] = field(default_factory=list)

    async def send_event(self, envelope: EventEnvelope) -> None:
        self.events.append(envelope)
        for predicate, fut in list(self._waiters):
            if not fut.done() and predicate(envelope):
                fut.set_result(envelope)
                self._waiters.remove((predicate, fut))

    async def send_audio(self, frame: bytes) -> None:
        self.audio.append(decode_audio_out(frame))

    async def close(self, code: int, reason: str) -> None:
        self.closed = (code, reason)

    # ---- helpers

    def types(self) -> list[str]:
        return [e.event_type for e in self.events]

    def of(self, event_type: str) -> list[EventEnvelope]:
        return [e for e in self.events if e.event_type == event_type]

    def last(self, event_type: str) -> EventEnvelope:
        return self.of(event_type)[-1]

    async def wait_for(self, event_type: str, timeout: float = 5.0, *, where=None, after: int = 0) -> EventEnvelope:
        def predicate(e: EventEnvelope) -> bool:
            return e.event_type == event_type and e.sequence > after and (where is None or where(e))

        for e in self.events:
            if predicate(e):
                return e
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._waiters.append((predicate, fut))
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            raise AssertionError(f"timed out waiting for {event_type}; saw {self.types()[-25:]}") from None


@dataclass
class Rig:
    session: Any
    transport: RecordingTransport
    store: InMemorySessionStore
    bus: InMemoryBus
    kv: InMemoryKV
    gateway: ModelGateway
    config: PlatformConfig
    events: SessionEventLog

    @property
    def stt(self):
        return self.gateway.provider("stt")

    @property
    def tts(self):
        return self.gateway.provider("tts")

    async def text(self, text: str) -> None:
        await self.session.on_message(TextInput(type="text.input", text=text))

    async def mic_on(self) -> None:
        await self.session.on_message(AudioStart(type="audio.start"))

    async def mic_off(self) -> None:
        await self.session.on_message(AudioStop(type="audio.stop"))

    async def feed(self, frames: list[bytes], realtime: bool = False) -> None:
        for i, frame in enumerate(frames):
            await self.session.on_audio(i, frame)
            if realtime:
                await asyncio.sleep(FRAME_MS / 1000)
            else:
                await asyncio.sleep(0)

    async def speak(self, heard_as: str, ms: int = 600) -> None:
        """Simulate an utterance: loud audio, then enough silence to trigger the endpoint."""
        self.stt.script(heard_as)
        await self.feed(tone(ms))
        await self.feed(silence(self.config.voice.endpoint_silence_ms + 100))

    async def idle(self, timeout: float = 5.0) -> None:
        """Wait until the agent has finished responding and nothing is pending."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            s = self.session
            busy = getattr(s, "_agent_busy", lambda: False)() or bool(getattr(s, "_finalize_tasks", None))
            if not busy and not getattr(s, "_announcements", None):
                return
            await asyncio.sleep(0.01)
        raise AssertionError("session did not become idle")

    async def close(self) -> None:
        if not self.session.ended:
            await self.session.end("test_finished")
        await self.gateway.close()


def make_test_config(**voice_overrides: Any) -> PlatformConfig:
    config = load_platform_config(REPO_ROOT / "infra" / "config" / "platform.yaml")
    config.voice.response_budget_ms = 3000
    config.tasks.cancel_grace_ms = 300
    for k, v in voice_overrides.items():
        setattr(config.voice, k, v)
    return config


async def make_rig(
    mode: SessionMode = SessionMode.HYBRID,
    *,
    session_cls=None,
    agent: AgentRuntimeConfig | None = None,
    config: PlatformConfig | None = None,
    role: str = "analyst",
    bus: InMemoryBus | None = None,
    kv: InMemoryKV | None = None,
    app_context: dict[str, Any] | None = None,
    consent: dict[str, Any] | None = None,
    attach: bool = True,
    profile_overrides: dict[str, str] | None = None,
    tts_ms_per_char: int = 6,
    enable_models: tuple[str, ...] = (),
) -> Rig:
    from duplex_voice.session import VoiceSession

    config = config or make_test_config()
    records = load_registry(REPO_ROOT / "models" / "registry.yaml")
    if profile_overrides:
        config.profiles["mock"] = {**config.profiles["mock"], **profile_overrides}
    for model_id in enable_models:
        # Models that ship disabled (the V2V mock) are only usable when a test turns them on explicitly.
        records[model_id] = records[model_id].model_copy(update={"enabled": True})
    gateway = ModelGateway(records, config, "mock")
    identity = SessionIdentity("org_test", "proj_test", "session_test", "conv_test")
    store = InMemorySessionStore()
    events = SessionEventLog(identity, store)
    bus = bus or InMemoryBus()
    kv = kv or InMemoryKV()
    ctx = SessionContext(
        identity=identity,
        mode=mode,
        agent=agent
        or AgentRuntimeConfig(
            name="Test agent",
            pages={"reports": "/reports", "dashboard": "/"},
            allowed_tools=["reports.search", "analytics.revenue", "calendar.schedule_review"],
        ),
        app_context=app_context or {"page": "/"},
        role=role,
        consent=consent or {},
    )
    deps = SessionDeps(events=events, store=store, bus=bus, kv=kv, gateway=gateway, config=config, priority=VoicePriority(kv))
    # The mock TTS "speaks" at 55 ms per character by default. Most tests do not
    # care about playback time, so they run with a much shorter one.
    gateway.provider("tts").ms_per_char = tts_ms_per_char
    session = (session_cls or VoiceSession)(ctx, deps)
    await session.start()
    transport = RecordingTransport()
    if attach:
        await session.attach(transport)
    return Rig(session, transport, store, bus, kv, gateway, config, events)


@dataclass
class WorkerRig:
    worker: Any
    tools: Any
    audit: Any
    data: Any
    retriever: Any

    async def stop(self) -> None:
        await self.worker.stop()


async def attach_worker(rig: Rig, *, approval_timeout_ms: int = 3000, ingest: bool = True) -> WorkerRig:
    """Run the real Reasoning Agent in-process on the rig's bus, with mock models,
    an in-memory retriever over the demo corpus and in-memory tool audit."""
    from duplex_reasoning.graph import ReasoningDeps
    from duplex_reasoning.rag import InMemoryRetriever, load_corpus
    from duplex_reasoning.worker import ReasoningWorker
    from duplex_tools.builtin import InMemoryDemoData, build_builtin_tools
    from duplex_tools.gateway import InMemoryToolAuditStore, ToolGateway

    retriever = InMemoryRetriever(rig.gateway.provider("embeddings"), rig.gateway.provider("reranker"))
    if ingest:
        await retriever.ingest("org_test", "proj_test", load_corpus(REPO_ROOT / "demo" / "corpus"))
    data = InMemoryDemoData()
    audit = InMemoryToolAuditStore()
    tools = ToolGateway(build_builtin_tools(retriever, data), audit, rig.kv, approval_timeout_ms=approval_timeout_ms, approval_poll_s=0.02)
    deps = ReasoningDeps(llm=rig.gateway.provider("reasoning_llm"), tools=tools, priority=VoicePriority(rig.kv, max_wait_s=0.5))
    worker = ReasoningWorker(bus=rig.bus, kv=rig.kv, deps=deps, config=rig.config)
    await worker.start()
    return WorkerRig(worker, tools, audit, data, retriever)
