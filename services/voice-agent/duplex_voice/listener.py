"""Listener mode (spec §11): receive audio, transcribe, analyse. Never speaks.

* Audio is refused until listening consent is recorded on the session.
* Transcript segments carry a session-level speaker label. The platform does
  not claim to know who is speaking; diarization is declared unsupported by the
  current STT adapter and no ``speaker.detected`` events are emitted.
* Rolling transcript windows go to the Reasoning Agent, which returns
  ``listener.insight`` events (summary, topics, action items, coaching).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from typing import Any

from duplex_adapters import ProviderError, STTCallbacks, STTStream, STTStreamConfig
from duplex_agent_contracts import TaskError, TaskKind
from duplex_contracts.events import (
    AudioInputEnded,
    AudioInputStarted,
    ListenerInsightPayload,
    SpeechStarted,
    SpeechStopped,
    Transcript,
)
from duplex_contracts.ws import AudioStart, AudioStop, ClientMessage, TextInput
from duplex_core import ids
from duplex_core.bus import BusUnavailable
from duplex_core.logging import get_logger

from .base import BaseSession, SessionContext, SessionDeps
from .coordinator import TaskCoordinator, TrackedTask
from .turns import TurnDetector, TurnSignal

log = get_logger("listener")

SPEAKER_LABEL = "speaker_1"
MAX_SEGMENTS = 400


class ListenerSession(BaseSession):
    mode_label = "listener"

    def __init__(self, ctx: SessionContext, deps: SessionDeps):
        super().__init__(ctx, deps)
        voice = self.config.voice
        self.detector = TurnDetector(
            threshold=voice.vad_threshold, min_speech_ms=voice.min_speech_ms,
            barge_in_min_speech_ms=voice.min_speech_ms, endpoint_silence_ms=voice.endpoint_silence_ms,
            max_turn_ms=voice.max_turn_ms,
        )
        self.coordinator = TaskCoordinator(
            identity=self.identity, events=self.events, store=self.store, bus=deps.bus, kv=deps.kv,
            tuning=self.config.tasks, allowed_tools=[], on_completed=self._on_insight, on_failed=self._on_analysis_failed,
        )
        self.segments: list[dict[str, Any]] = []
        self.summary = ""
        self._analysed_upto = 0
        self._analysis_running = False
        self._final_requested = False
        self._last_analysis_at = time.monotonic()
        self._stt_stream: STTStream | None = None
        self._turn_id: str | None = None
        self._preroll: deque[bytes] = deque()
        self._preroll_bytes = 0
        self._preroll_limit = (voice.pre_roll_ms + voice.min_speech_ms + 100) * 32
        self._finalize_tasks: set[asyncio.Task] = set()
        self._in_frames = 0
        self.vad_stream = None
        self.stt = None

    @property
    def consented(self) -> bool:
        return bool(self.ctx.consent.get("listening_consent"))

    async def start(self) -> None:
        self.vad_stream = self.deps.gateway.provider("vad").create_stream()
        self.stt = self.deps.gateway.provider("stt")
        await super().start()
        await self.coordinator.start()

    async def on_attached(self, resumed: bool) -> None:
        await self.set_state("idle")

    async def on_detached(self) -> None:
        await self._drop_stream()

    async def on_ending(self, reason: str) -> None:
        await self._drop_stream()
        for t in list(self._finalize_tasks):
            t.cancel()
        await self.coordinator.close(reason)

    # ------------------------------------------------------------------ inbound

    async def on_client_message(self, msg: ClientMessage) -> None:
        if isinstance(msg, AudioStart):
            if not self.consented:
                # Fail closed: no consent, no listening.
                await self.emit_error(
                    "consent_required", "listener mode needs listening consent recorded on the session before audio starts",
                    component="listener",
                )
                await self.store.audit("client", "listener.audio_refused", self.identity.session_id, "consent_required")
                return
            self._audio_on = True
            self._final_requested = False
            self.detector.reset()
            self.vad_stream.reset()
            await self.events.emit("audio.input.started", AudioInputStarted(format=msg.format), source="client")
            await self.set_state("listening")
            await self.store.audit("client", "listener.started", self.identity.session_id, "ok", {"consent": self.ctx.consent})
        elif isinstance(msg, AudioStop):
            if not self._audio_on:
                return
            self._audio_on = False
            if self.detector.in_speech:
                speech_ms = self.detector.turn_ms
                self.detector.reset()
                await self._on_speech_end(speech_ms)
            await self.events.emit(
                "audio.input.ended", AudioInputEnded(frames=self._in_frames, duration_ms=int(self.in_audio_ms)), source="client"
            )
            await self.set_state("idle")
            self._final_requested = True
            await self._maybe_analyse()
        elif isinstance(msg, TextInput):
            if not self.consented:
                await self.emit_error("consent_required", "listening consent is required", component="listener")
                return
            # A typed segment: same path as a transcribed one (tests, accessibility).
            await self._add_segment(msg.text.strip(), ids.turn_id(), source="client.text")

    async def on_audio(self, sequence: int, pcm: bytes) -> None:
        if not self._audio_on or self.ended:
            return
        self._touch()
        self._in_frames += 1
        self.in_audio_ms += len(pcm) / 32
        self._preroll.append(pcm)
        self._preroll_bytes += len(pcm)
        while self._preroll_bytes > self._preroll_limit and len(self._preroll) > 1:
            self._preroll_bytes -= len(self._preroll.popleft())
        was_streaming = self._stt_stream is not None
        for prob in self.vad_stream.process(pcm):
            signal = self.detector.on_window(prob)
            if signal == TurnSignal.SPEECH_START:
                await self._on_speech_start()
                was_streaming = False
            elif signal in (TurnSignal.SPEECH_END, TurnSignal.MAX_TURN):
                await self._on_speech_end(self.detector.turn_ms)
        if was_streaming and self._stt_stream is not None:
            try:
                await self._stt_stream.send_audio(pcm)
            except ProviderError as exc:
                await self._drop_stream()
                await self.provider_error(exc, "speech_to_text")

    async def _on_speech_start(self) -> None:
        self._turn_id = ids.turn_id()
        turn_id = self._turn_id
        await self.events.emit("speech.started", SpeechStarted(), turn_id=turn_id, source="vad")

        async def on_partial(text: str) -> None:
            if text and self._turn_id == turn_id:
                await self.events.emit(
                    "transcript.partial",
                    Transcript(text=text, language=self.ctx.language, is_final=False, speaker_label=SPEAKER_LABEL),
                    turn_id=turn_id, source=self.stt.source,
                )

        try:
            self._stt_stream = await self.stt.start_stream(
                STTStreamConfig(language=self.ctx.language, session_id=self.identity.session_id), STTCallbacks(on_partial=on_partial)
            )
            await self._stt_stream.send_audio(b"".join(self._preroll))
        except ProviderError as exc:
            self._stt_stream = None
            await self.provider_error(exc, "speech_to_text")

    async def _on_speech_end(self, speech_ms: int) -> None:
        stream, self._stt_stream = self._stt_stream, None
        turn_id, self._turn_id = self._turn_id, None
        if turn_id is None:
            return
        await self.events.emit("speech.stopped", SpeechStopped(duration_ms=speech_ms), turn_id=turn_id, source="vad")
        if stream is None:
            return
        task = asyncio.create_task(self._finalize(stream, turn_id))
        self._finalize_tasks.add(task)
        task.add_done_callback(self._finalize_tasks.discard)

    async def _finalize(self, stream: STTStream, turn_id: str) -> None:
        started = time.perf_counter()
        try:
            final = await stream.finish_turn()
        except ProviderError as exc:
            await self.provider_error(exc, "speech_to_text")
            return
        finally:
            with contextlib.suppress(Exception):
                await stream.close()
        await self._add_segment(final.text.strip(), turn_id, source=self.stt.source, latency_ms=int((time.perf_counter() - started) * 1000))

    async def _drop_stream(self) -> None:
        stream, self._stt_stream = self._stt_stream, None
        self._turn_id = None
        self.detector.reset()
        if stream is not None:
            with contextlib.suppress(Exception):
                await stream.close()

    # ------------------------------------------------------------------ analysis

    async def _add_segment(self, text: str, turn_id: str, *, source: str, latency_ms: int | None = None) -> None:
        if not text:
            return
        envelope = await self.events.emit(
            "transcript.final",
            Transcript(text=text, language=self.ctx.language, is_final=True, speaker_label=SPEAKER_LABEL, stt_latency_ms=latency_ms),
            turn_id=turn_id, source=source,
        )
        self.segments.append({"speaker_label": SPEAKER_LABEL, "text": text, "sequence": envelope.sequence})
        del self.segments[:-MAX_SEGMENTS]
        await self.store.save_turn(
            {"id": turn_id, "conversation_id": self.identity.conversation_id, "role": "user", "text": text, "status": "completed"}
        )
        await self._maybe_analyse()

    async def _maybe_analyse(self) -> None:
        if self._analysis_running or self.ended:
            return
        pending = len(self.segments) - self._analysed_upto
        tuning = self.config.tasks
        due = (
            pending >= tuning.listener_window_segments
            or (pending > 0 and time.monotonic() - self._last_analysis_at >= tuning.listener_window_seconds)
            or (self._final_requested and (pending > 0 or not self.summary) and bool(self.segments))
        )
        if not due:
            return
        final = self._final_requested
        window = self.segments[-60:] if final else self.segments[max(self._analysed_upto - 4, 0) :]
        upto = len(self.segments)
        self._analysis_running = True
        try:
            await self.coordinator.delegate(
                "Summarise the conversation so far" if not final else "Final summary of the conversation",
                kind=TaskKind.LISTENER_ANALYSIS,
                deadline_ms=self.ctx.agent.task_deadline_ms,
                context={
                    "segments": [{"speaker_label": s["speaker_label"], "text": s["text"]} for s in window],
                    "previous_summary": self.summary,
                    "final": final,
                    "window_start_seq": window[0]["sequence"] if window else 0,
                    "window_end_seq": window[-1]["sequence"] if window else 0,
                },
            )
            self._analysed_upto = upto
            self._last_analysis_at = time.monotonic()
            if final:
                self._final_requested = False
        except BusUnavailable as exc:
            self._analysis_running = False
            await self.emit_error("bus_unavailable", str(exc), retryable=True, component="event-bus")

    async def _on_insight(self, task: TrackedTask, result: dict[str, Any]) -> None:
        self._analysis_running = False
        self.summary = str(result.get("summary", ""))[:700]
        await self.events.emit(
            "listener.insight",
            ListenerInsightPayload(
                summary=result.get("summary", ""), topics=result.get("topics", []),
                action_items=result.get("action_items", []), coaching=result.get("coaching", []), final=bool(result.get("final")),
            ),
            task_id=task.task_id, source="reasoning-agent",
        )
        await self._maybe_analyse()

    async def _on_analysis_failed(self, task: TrackedTask, error: TaskError) -> None:
        self._analysis_running = False
        await self.emit_error(error.code, f"listener analysis failed: {error.message}", retryable=error.retryable, component="reasoning-agent")
