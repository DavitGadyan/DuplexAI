"""Cascaded and hybrid voice session: Agent 1, the Foreground Voice Agent (spec §4.1, §4.3, §22.2).

Pipeline for one user turn::

    mic PCM -> VAD -> turn detector -> STT -> foreground model -> sentence splitter -> TTS -> client

What this class owns:

* the live audio channel, turn-taking, endpointing and barge-in;
* TTS playback and its cancellation (generation IDs reject stale audio);
* the decision to answer now or delegate to the Reasoning Agent;
* speaking task results when the floor is free.

What it never does: wait synchronously for a background task, or let the
Reasoning Agent write to the audio stream.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from duplex_adapters import ProviderError, STTCallbacks, STTStream, STTStreamConfig, TTSConfig
from duplex_agent_contracts import ConversationExcerpt, TaskError, VoiceDecision, VoiceRoute
from duplex_contracts.envelope import utcnow
from duplex_contracts.events import (
    AgentInterrupted,
    AgentResponseCompleted,
    AgentResponseDelta,
    AgentResponseStarted,
    AudioInputEnded,
    AudioInputStarted,
    AudioOutputCancelled,
    AudioOutputEnded,
    AudioOutputStarted,
    SpeechStarted,
    SpeechStopped,
    ToolEvent,
    Transcript,
    TurnCompleted,
    TurnMetrics,
    TurnStarted,
)
from duplex_contracts.session import OUTPUT_AUDIO_FORMAT, SessionMode
from duplex_contracts.ws import (
    AudioStart,
    AudioStop,
    ClientMessage,
    PlaybackProgress,
    TextInput,
    encode_audio_out,
)
from duplex_core import ids
from duplex_core.bus import BusUnavailable
from duplex_core.logging import get_logger
from duplex_core.telemetry import (
    BARGE_IN_STOP,
    INTERRUPTIONS,
    LLM_FIRST_TOKEN,
    STALE_AUDIO_DROPPED,
    STT_FINAL_LATENCY,
    STT_PARTIAL_LATENCY,
    TIME_TO_FIRST_AUDIO,
    TTS_FIRST_AUDIO,
    current_trace_id,
    current_traceparent,
    span,
)

from .actions import ActionRouter
from .base import BaseSession, SessionContext, SessionDeps
from .coordinator import TaskCoordinator, TaskLimitReached, TaskNotActive, TrackedTask
from .foreground import (
    DEFAULT_PERSONA,
    DecisionReady,
    ForegroundAgent,
    ForegroundContext,
    RouteChosen,
    SayDelta,
)
from .text import SentenceSplitter, clean_for_speech, truncate_spoken
from .turns import Generation, GenerationTracker, TurnDetector, TurnSignal

log = get_logger("voice-session")

OUT_BYTES_PER_MS = OUTPUT_AUDIO_FORMAT.sample_rate * 2 // 1000
MAX_OUT_FRAME_BYTES = OUT_BYTES_PER_MS * 60

_YES = re.compile(r"^\s*(yes|yeah|yep|yup|sure|ok|okay|confirm|confirmed|go ahead|do it|please do|approve|approved|correct|affirmative)\b", re.I)
_NO = re.compile(r"^\s*(no|nope|nah|don't|do not|cancel|stop|decline|reject|negative|never mind|nevermind)\b", re.I)
# Short phrases Whisper-family models emit for silence or noise.
_NOISE_TRANSCRIPTS = {"", ".", "you", "thank you.", "thank you", "thanks for watching!", "bye.", "bye", "uh", "um", "hmm"}

SAY_FALLBACK = {
    VoiceRoute.DELEGATE: "I'll look into that now.",
    VoiceRoute.UPDATE_TASK: "Got it, I'll adjust that.",
    VoiceRoute.CANCEL_TASK: "Okay, I've stopped that.",
    VoiceRoute.NAVIGATE: "Opening it now.",
    VoiceRoute.CLARIFY: "Could you tell me a bit more?",
    VoiceRoute.ANSWER: "",
}


def classify_yes_no(text: str) -> bool | None:
    if _YES.match(text):
        return True
    if _NO.match(text):
        return False
    return None


@dataclass
class ActiveResponse:
    generation: Generation
    reason: str
    turn_id: str | None
    started_at: float = field(default_factory=time.perf_counter)
    speech_end_at: float | None = None
    route: VoiceRoute | None = None
    text_parts: list[str] = field(default_factory=list)
    # (sentence, start_ms, end_ms) on the output audio timeline.
    timeline: list[tuple[str, int, int]] = field(default_factory=list)
    sent_ms: float = 0.0
    audio_seq: int = 0
    audio_started: bool = False
    first_audio_at: float | None = None
    first_token_at: float | None = None
    client_played_ms: int | None = None
    playback_done: asyncio.Event = field(default_factory=asyncio.Event)
    tts_failed: bool = False
    sentence_queued: bool = False
    trace_id: str | None = None
    traceparent: str | None = None

    @property
    def text(self) -> str:
        return "".join(self.text_parts).strip()

    def played_ms(self) -> int:
        """Best estimate of how much audio the user heard: the client's own report
        when available, otherwise wall-clock since the first frame was sent."""
        if not self.audio_started or self.first_audio_at is None:
            return 0
        if self.client_played_ms is not None:
            return int(min(self.client_played_ms, self.sent_ms))
        return int(min((time.perf_counter() - self.first_audio_at) * 1000, self.sent_ms))


@dataclass
class UserTurn:
    turn_id: str
    started_at: float
    speech_end_at: float | None = None
    first_partial_at: float | None = None
    last_partial: str = ""


@dataclass
class Announcement:
    kind: str  # result | failure | static
    text: str = ""
    task: TrackedTask | None = None
    result: dict[str, Any] | None = None


class VoiceSession(BaseSession):
    mode_label = "voice"

    def __init__(self, ctx: SessionContext, deps: SessionDeps):
        super().__init__(ctx, deps)
        voice_cfg = self.config.voice
        self.hybrid = ctx.mode == SessionMode.HYBRID
        self.generations = GenerationTracker()
        self.detector = TurnDetector(
            threshold=voice_cfg.vad_threshold,
            min_speech_ms=voice_cfg.min_speech_ms,
            barge_in_min_speech_ms=voice_cfg.barge_in_min_speech_ms,
            endpoint_silence_ms=voice_cfg.endpoint_silence_ms,
            max_turn_ms=voice_cfg.max_turn_ms,
        )
        self.actions = ActionRouter(self.events, self.store, specs=deps.action_specs, role=ctx.role)
        self.coordinator = TaskCoordinator(
            identity=self.identity,
            events=self.events,
            store=self.store,
            bus=deps.bus,
            kv=deps.kv,
            tuning=self.config.tasks,
            allowed_tools=ctx.agent.allowed_tools,
            agent_target=ctx.agent.background_agent,
            context_provider=self.context_snapshot,
            excerpt_provider=self._excerpt,
            on_completed=self._on_task_completed,
            on_failed=self._on_task_failed,
            on_tool_approval=self._on_tool_approval,
            on_ended=self._on_task_ended,
        )
        self.history: deque[dict[str, str]] = deque(maxlen=voice_cfg.max_history_turns * 2)
        self.recent_results: deque[dict[str, str]] = deque(maxlen=4)
        self._announcements: deque[Announcement] = deque()
        self._active: ActiveResponse | None = None
        self._response_task: asyncio.Task | None = None
        self._finalize_tasks: set[asyncio.Task] = set()
        self._stt_stream: STTStream | None = None
        self._user_turn: UserTurn | None = None
        self._preroll: deque[bytes] = deque()
        self._preroll_bytes = 0
        self._preroll_limit = (voice_cfg.pre_roll_ms + voice_cfg.barge_in_min_speech_ms + 100) * 32
        self._in_frames = 0
        self._tts_config = TTSConfig(
            voice=ctx.voice or ctx.agent.voice or voice_cfg.default_voice,
            language=ctx.language,
            sample_rate=OUTPUT_AUDIO_FORMAT.sample_rate,
        )
        self.vad_stream = None
        self.stt = None
        self.tts = None
        self.foreground: ForegroundAgent | None = None

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        gateway = self.deps.gateway
        # Building providers here makes configuration problems fail the join, not the first turn.
        self.vad_stream = gateway.provider("vad").create_stream()
        self.stt = gateway.provider("stt")
        self.tts = gateway.provider("tts")
        self.foreground = ForegroundAgent(gateway.provider("voice_llm"), max_say_chars=self.config.voice.max_say_chars)
        await super().start()
        await self.coordinator.start()

    async def on_attached(self, resumed: bool) -> None:
        if not resumed and self.ctx.agent.greeting:
            self._announcements.append(Announcement("static", text=self.ctx.agent.greeting))
        self._maybe_announce()

    async def on_detached(self) -> None:
        # Nobody is listening: stop speaking and drop the half-captured utterance.
        await self._interrupt("superseded")
        await self._abandon_user_turn()

    async def on_ending(self, reason: str) -> None:
        await self._interrupt("session_ended")
        await self._abandon_user_turn()
        for t in list(self._finalize_tasks):
            t.cancel()
        await self.coordinator.close(reason)

    # ------------------------------------------------------------------ inbound control

    async def on_client_message(self, msg: ClientMessage) -> None:
        if isinstance(msg, AudioStart):
            self._audio_on = True
            self.detector.reset()
            if self.vad_stream:
                self.vad_stream.reset()
            await self.events.emit("audio.input.started", AudioInputStarted(format=msg.format), source="client")
        elif isinstance(msg, AudioStop):
            if self._audio_on:
                self._audio_on = False
                if self.detector.in_speech:
                    # Mic closed mid-utterance: treat it as the end of the turn.
                    speech_ms = self.detector.turn_ms
                    self.detector.reset()
                    await self._on_speech_end(speech_ms)
                await self.events.emit(
                    "audio.input.ended", AudioInputEnded(frames=self._in_frames, duration_ms=int(self.in_audio_ms)), source="client"
                )
        elif isinstance(msg, TextInput):
            await self._on_text_input(msg.text)

    async def on_app_event(self, name: str, payload: dict[str, Any]) -> None:
        if name in ("app.user_confirmed", "app.user_rejected"):
            approved = name == "app.user_confirmed"
            pending = await self.actions.resolve_confirmation(payload.get("action_id"), approved, decided_by="user_ui")
            if pending is None:
                await self.emit_error("confirmation_unknown", "no pending confirmation matches that action_id", component="action-router")
        elif name in ("app.action_completed", "app.action_failed"):
            await self.actions.record_result(
                str(payload.get("action_id", "")),
                name == "app.action_completed",
                result=payload.get("result") if isinstance(payload.get("result"), dict) else None,
                error=str(payload.get("error", "")),
            )

    async def on_task_cancel(self, task_id: str) -> None:
        if not await self.coordinator.cancel(task_id, "user_requested"):
            await self.emit_error("task_not_active", f"task {task_id} is not running", component="task-coordinator")

    async def on_playback_progress(self, msg: PlaybackProgress) -> None:
        resp = self._active
        if resp and resp.generation.response_id == msg.response_id:
            resp.client_played_ms = msg.played_ms
            if msg.ended:
                resp.playback_done.set()

    # ------------------------------------------------------------------ audio in

    def _agent_busy(self) -> bool:
        return self._response_task is not None and not self._response_task.done()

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
            signal = self.detector.on_window(prob, agent_busy=self._agent_busy())
            if signal == TurnSignal.SPEECH_START:
                await self._on_speech_start()
                was_streaming = False  # pre-roll already contains this frame
            elif signal in (TurnSignal.SPEECH_END, TurnSignal.MAX_TURN):
                await self._on_speech_end()
        if was_streaming and self._stt_stream is not None:
            await self._stt_send(pcm)

    async def _stt_send(self, pcm: bytes) -> None:
        try:
            await self._stt_stream.send_audio(pcm)
        except ProviderError as exc:
            stream, self._stt_stream = self._stt_stream, None
            with contextlib.suppress(Exception):
                await stream.close()
            await self.provider_error(exc, "speech_to_text")

    async def _on_speech_start(self) -> None:
        onset = time.perf_counter() - self.detector.onset_ms / 1000
        busy = self._agent_busy()
        if busy:
            await self._interrupt("barge_in", detected_at=onset)
        turn = UserTurn(turn_id=ids.turn_id(), started_at=onset)
        self._user_turn = turn
        await self.events.emit("speech.started", SpeechStarted(during_agent_speech=busy), turn_id=turn.turn_id, source="vad")
        await self.events.emit("turn.started", TurnStarted(role="user"), turn_id=turn.turn_id)
        await self.set_state("listening")

        async def on_partial(text: str) -> None:
            if not text or text == turn.last_partial or self._user_turn is not turn:
                return
            turn.last_partial = text
            if turn.first_partial_at is None:
                turn.first_partial_at = time.perf_counter()
                STT_PARTIAL_LATENCY.observe(turn.first_partial_at - turn.started_at)
            await self.events.emit(
                "transcript.partial", Transcript(text=text, language=self.ctx.language, is_final=False),
                turn_id=turn.turn_id, source=self.stt.source,
            )

        try:
            self._stt_stream = await self.stt.start_stream(
                STTStreamConfig(language=self.ctx.language, session_id=self.identity.session_id), STTCallbacks(on_partial=on_partial)
            )
            await self._stt_stream.send_audio(b"".join(self._preroll))
        except ProviderError as exc:
            self._stt_stream = None
            await self.provider_error(exc, "speech_to_text")

    async def _on_speech_end(self, speech_ms: int | None = None) -> None:
        speech_ms = self.detector.turn_ms if speech_ms is None else speech_ms
        turn, self._user_turn = self._user_turn, None
        stream, self._stt_stream = self._stt_stream, None
        if turn is None:
            return
        turn.speech_end_at = time.perf_counter()
        await self.events.emit(
            "speech.stopped", SpeechStopped(duration_ms=speech_ms), turn_id=turn.turn_id, source="vad"
        )
        if stream is None:
            # STT was unavailable for this utterance. The error is already on the stream.
            await self.set_state("idle")
            self._maybe_announce()
            return
        await self.set_state("thinking")
        task = asyncio.create_task(self._finalize_turn(stream, turn, speech_ms))
        self._finalize_tasks.add(task)
        task.add_done_callback(self._finalize_tasks.discard)

    async def _abandon_user_turn(self) -> None:
        self._user_turn = None
        self.detector.reset()
        stream, self._stt_stream = self._stt_stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                await stream.close()

    async def _finalize_turn(self, stream: STTStream, turn: UserTurn, speech_ms: int) -> None:
        try:
            final = await stream.finish_turn()
        except ProviderError as exc:
            await self.provider_error(exc, "speech_to_text")
            await self._idle_if_free()
            return
        finally:
            with contextlib.suppress(Exception):
                await stream.close()
        stt_latency = time.perf_counter() - (turn.speech_end_at or time.perf_counter())
        STT_FINAL_LATENCY.observe(stt_latency)
        text = final.text.strip()
        if text.lower() in _NOISE_TRANSCRIPTS and speech_ms < 1200:
            text = ""
        await self.events.emit(
            "transcript.final",
            Transcript(text=text, language=final.language, is_final=True, stt_latency_ms=int(stt_latency * 1000)),
            turn_id=turn.turn_id, source=self.stt.source,
        )
        if not text:
            await self._idle_if_free()
            return
        metrics = TurnMetrics(endpoint_ms=self.config.voice.endpoint_silence_ms, stt_final_ms=int(stt_latency * 1000))
        await self._record_user_turn(turn.turn_id, text, metrics)
        await self._handle_user_text(text, turn.turn_id, speech_end_at=turn.speech_end_at)

    async def _idle_if_free(self) -> None:
        if not self._agent_busy() and not self.detector.in_speech:
            await self.set_state("idle")
            self._maybe_announce()

    async def _on_text_input(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if self._agent_busy():
            await self._interrupt("superseded")
        turn_id = ids.turn_id()
        await self.events.emit("turn.started", TurnStarted(role="user"), turn_id=turn_id, source="client")
        await self.events.emit(
            "transcript.final", Transcript(text=text, language=self.ctx.language, is_final=True), turn_id=turn_id, source="client.text"
        )
        await self._record_user_turn(turn_id, text, TurnMetrics())
        await self._handle_user_text(text, turn_id, speech_end_at=time.perf_counter())

    async def _record_user_turn(self, turn_id: str, text: str, metrics: TurnMetrics) -> None:
        self.history.append({"role": "user", "text": text})
        await self.events.emit("turn.completed", TurnCompleted(role="user", text=text, metrics=metrics), turn_id=turn_id)
        await self.store.save_turn(
            {
                "id": turn_id, "conversation_id": self.identity.conversation_id, "role": "user", "text": text,
                "status": "completed", "metrics": metrics.model_dump(exclude_none=True), "completed_at": utcnow(),
            }
        )
        await self.store.update_session(current_turn_id=turn_id)

    # ------------------------------------------------------------------ responding

    async def _handle_user_text(self, text: str, turn_id: str, *, speech_end_at: float | None) -> None:
        if self.detector.in_speech:
            # The user is already talking again. Their words are in history; the
            # reply to the next utterance will take both into account.
            return
        pending = self.actions.oldest_pending()
        if pending is not None:
            verdict = classify_yes_no(text)
            if verdict is not None:
                await self.actions.resolve_confirmation(None, verdict, decided_by="user_voice")
                say = "Okay, confirmed." if verdict else "Okay, I won't do that."
                await self._start_response(lambda resp: self._body_static(resp, say), reason="system", turn_id=turn_id)
                return
        await self._start_response(
            lambda resp: self._body_user_turn(resp, text, turn_id),
            reason="user_turn", turn_id=turn_id, speech_end_at=speech_end_at,
        )

    async def _start_response(self, body, *, reason: str, turn_id: str | None, speech_end_at: float | None = None) -> None:
        if self._agent_busy():
            await self._interrupt("superseded")
        resp = ActiveResponse(generation=self.generations.begin(), reason=reason, turn_id=turn_id, speech_end_at=speech_end_at)
        self._active = resp
        self._response_task = asyncio.create_task(self._run_response(resp, body))

    async def _run_response(self, resp: ActiveResponse, body) -> None:
        status = "completed"
        with span("voice.response", reason=resp.reason, session_id=self.identity.session_id, response_id=resp.generation.response_id):
            resp.trace_id = current_trace_id()
            resp.traceparent = current_traceparent()
            await self.set_state("thinking")
            await self.events.emit(
                "agent.response.started",
                AgentResponseStarted(
                    response_id=resp.generation.response_id, generation_id=resp.generation.generation_id, reason=resp.reason  # type: ignore[arg-type]
                ),
                turn_id=resp.turn_id, trace_id=resp.trace_id,
            )
            try:
                async with self.deps.priority.voice_turn():
                    await body(resp)
                await self._await_playback(resp)
            except asyncio.CancelledError:
                # Bookkeeping for an interrupted response is done by _interrupt().
                raise
            except Exception as exc:  # noqa: BLE001 - never let a response crash the session
                status = "failed"
                log.exception("response_failed", session_id=self.identity.session_id)
                await self.emit_error("response_failed", f"{type(exc).__name__}: {exc}", retryable=True, component="voice-agent")
            # Release the slot before any further await: from here an interrupt is a
            # no-op for this response, so completion is emitted exactly once.
            if self._active is resp:
                self._active = None
                self._response_task = None
            await self._complete_response(resp, status)

    async def _complete_response(self, resp: ActiveResponse, status: str) -> None:
        self.generations.finish(resp.generation)
        text = resp.text
        now = time.perf_counter()
        metrics = TurnMetrics(
            llm_first_token_ms=_ms(resp.started_at, resp.first_token_at),
            tts_first_audio_ms=_ms(resp.started_at, resp.first_audio_at),
            time_to_first_audio_ms=_ms(resp.speech_end_at, resp.first_audio_at),
            total_ms=int((now - resp.started_at) * 1000),
        )
        if text:
            self.history.append({"role": "assistant", "text": text})
        await self.events.emit(
            "agent.response.completed",
            AgentResponseCompleted(
                response_id=resp.generation.response_id, generation_id=resp.generation.generation_id, text=text,
                route=resp.route.value if resp.route else None, status=status, metrics=metrics,  # type: ignore[arg-type]
            ),
            turn_id=resp.turn_id, trace_id=resp.trace_id,
        )
        await self._save_assistant_turn(resp, text, status if status == "interrupted" else "completed", metrics)
        if not self.detector.in_speech and not self._agent_busy():
            await self.set_state("idle")
        self._maybe_announce()

    async def _save_assistant_turn(self, resp: ActiveResponse, text: str, status: str, metrics: TurnMetrics) -> None:
        if not text and status == "completed":
            return
        assistant_turn = ids.turn_id()
        await self.events.emit(
            "turn.completed", TurnCompleted(role="assistant", text=text, status=status, metrics=metrics),  # type: ignore[arg-type]
            turn_id=assistant_turn, trace_id=resp.trace_id,
        )
        await self.store.save_turn(
            {
                "id": assistant_turn, "conversation_id": self.identity.conversation_id, "role": "assistant", "text": text,
                "status": status, "response_id": resp.generation.response_id, "trace_id": resp.trace_id,
                "metrics": metrics.model_dump(exclude_none=True), "completed_at": utcnow(),
            }
        )

    async def _interrupt(self, reason: str, detected_at: float | None = None) -> None:
        """Stop the current response (spec §8.3). Safe to call when nothing is playing."""
        resp, task = self._active, self._response_task
        if resp is None or task is None or task.done():
            return
        self._active = None
        self._response_task = None
        # 1-3. Invalidate the generation first: from here on no frame of this response is sent.
        self.generations.invalidate()
        played_ms = resp.played_ms()
        task.cancel()
        with contextlib.suppress(Exception):
            await self.tts.cancel(resp.generation.response_id)
        if resp.audio_started:
            await self.events.emit(
                "audio.output.cancelled",
                AudioOutputCancelled(
                    response_id=resp.generation.response_id, generation_id=resp.generation.generation_id,
                    reason=reason if reason in ("barge_in", "superseded", "session_ended") else "error",  # type: ignore[arg-type]
                ),
                turn_id=resp.turn_id,
            )
        if detected_at is not None:
            BARGE_IN_STOP.observe(time.perf_counter() - detected_at)
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        # 4-5. Keep what was actually heard, marked interrupted.
        spoken = truncate_spoken(resp.timeline, played_ms) if resp.audio_started else ""
        INTERRUPTIONS.inc()
        await self.events.emit(
            "agent.interrupted",
            AgentInterrupted(
                response_id=resp.generation.response_id, generation_id=resp.generation.generation_id,
                spoken_text=spoken, played_ms=played_ms, reason="barge_in" if reason == "barge_in" else "superseded",
            ),
            turn_id=resp.turn_id,
        )
        metrics = TurnMetrics(total_ms=int((time.perf_counter() - resp.started_at) * 1000))
        if spoken:
            self.history.append({"role": "assistant", "text": spoken + " [interrupted]"})
        await self.events.emit(
            "agent.response.completed",
            AgentResponseCompleted(
                response_id=resp.generation.response_id, generation_id=resp.generation.generation_id, text=spoken,
                route=resp.route.value if resp.route else None, status="interrupted", metrics=metrics,
            ),
            turn_id=resp.turn_id,
        )
        await self._save_assistant_turn(resp, spoken, "interrupted", metrics)

    # ------------------------------------------------------------------ response bodies

    async def _body_static(self, resp: ActiveResponse, text: str) -> None:
        await self._say(resp, text)
        await self._drain_speech(resp, [text])

    async def _body_user_turn(self, resp: ActiveResponse, text: str, turn_id: str) -> None:
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speaker(resp, queue))
        filler = asyncio.create_task(self._filler(resp, queue))
        try:
            try:
                decision = await self._decide(resp, text, queue)
                await self._execute_route(resp, decision, text, turn_id, queue)
            except ProviderError as exc:
                await self.provider_error(exc, "voice_llm")
                await self._say(resp, "Sorry, I can't respond right now. Please try again in a moment.", queue)
            finally:
                filler.cancel()
            queue.put_nowait(None)
            await speaker
        except BaseException:
            speaker.cancel()
            with contextlib.suppress(BaseException):
                await speaker
            raise

    async def _decide(self, resp: ActiveResponse, text: str, queue: asyncio.Queue[str | None]) -> VoiceDecision:
        history = list(self.history)
        if history and history[-1] == {"role": "user", "text": text}:
            history = history[:-1]  # the current turn is passed separately
        ctx = ForegroundContext(
            user_text=text,
            history=history,
            app_context=self.context_snapshot(),
            active_tasks=[t.summary() for t in self.coordinator.active()],
            recent_results=list(self.recent_results),
            pages=self.ctx.agent.pages,
            allow_delegate=self.hybrid,
            persona=self.ctx.agent.persona or DEFAULT_PERSONA,
            language=self.ctx.language,
        )
        splitter = SentenceSplitter()
        decision: VoiceDecision | None = None
        async for event in self.foreground.decide(ctx):
            if isinstance(event, RouteChosen):
                resp.route = event.route
            elif isinstance(event, SayDelta):
                if resp.first_token_at is None:
                    resp.first_token_at = time.perf_counter()
                    LLM_FIRST_TOKEN.labels(role="voice").observe(resp.first_token_at - resp.started_at)
                await self._emit_delta(resp, event.text)
                for sentence in splitter.feed(event.text):
                    resp.sentence_queued = True
                    queue.put_nowait(sentence)
            elif isinstance(event, DecisionReady):
                decision = event.decision
        for sentence in splitter.flush():
            resp.sentence_queued = True
            queue.put_nowait(sentence)
        if decision is None:
            decision = VoiceDecision(route=VoiceRoute.ANSWER, say=resp.text)
        resp.route = decision.route
        if not resp.text and SAY_FALLBACK[decision.route]:
            await self._say(resp, SAY_FALLBACK[decision.route], queue)
        return decision

    async def _execute_route(
        self, resp: ActiveResponse, decision: VoiceDecision, user_text: str, turn_id: str, queue: asyncio.Queue[str | None]
    ) -> None:
        """Deterministic side effects of the model's decision. Nothing here blocks on a task result."""
        route = decision.route
        try:
            if route == VoiceRoute.DELEGATE:
                await self.coordinator.delegate(
                    decision.query.strip() or user_text, parent_turn_id=turn_id,
                    deadline_ms=self.ctx.agent.task_deadline_ms, trace_id=resp.trace_id, traceparent=resp.traceparent,
                )
            elif route == VoiceRoute.UPDATE_TASK:
                task = self.coordinator.latest_active()
                if task is None:
                    await self.coordinator.delegate(
                        decision.query.strip() or user_text, parent_turn_id=turn_id, trace_id=resp.trace_id, traceparent=resp.traceparent
                    )
                else:
                    await self.coordinator.refine(task.task_id, decision.query.strip() or user_text, parent_turn_id=turn_id)
            elif route == VoiceRoute.CANCEL_TASK:
                everything = bool(re.search(r"\b(all|everything|both)\b", user_text, re.I))
                targets = self.coordinator.active() if everything else [t for t in [self.coordinator.latest_active()] if t]
                for task in targets:
                    await self.coordinator.cancel(task.task_id, "user_requested")
            elif route == VoiceRoute.NAVIGATE:
                path = self.ctx.agent.pages.get(decision.target)
                if path:
                    await self.actions.dispatch("ui.navigate", {"path": path}, origin="voice_agent", turn_id=turn_id)
        except TaskLimitReached:
            await self._say(resp, "I'm already working on several things. Ask me again once one of them finishes.", queue)
        except TaskNotActive:
            await self._say(resp, "That task has already finished.", queue)
        except BusUnavailable as exc:
            await self.emit_error("bus_unavailable", str(exc), retryable=True, component="event-bus")
            await self._say(resp, "I couldn't start that just now. Please try again in a moment.", queue)

    async def _body_announcement(self, resp: ActiveResponse, ann: Announcement) -> None:
        if ann.kind != "result" or ann.result is None or ann.task is None:
            await self._body_static(resp, ann.text)
            return
        resp.turn_id = ann.task.parent_turn_id
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speaker(resp, queue))
        try:
            splitter = SentenceSplitter()
            try:
                async for delta in self.foreground.summarize_result(
                    request=ann.task.query, result=ann.result, language=self.ctx.language
                ):
                    if resp.first_token_at is None:
                        resp.first_token_at = time.perf_counter()
                        LLM_FIRST_TOKEN.labels(role="voice").observe(resp.first_token_at - resp.started_at)
                    await self._emit_delta(resp, delta)
                    for sentence in splitter.feed(delta):
                        queue.put_nowait(sentence)
                for sentence in splitter.flush():
                    queue.put_nowait(sentence)
            except ProviderError as exc:
                await self.provider_error(exc, "voice_llm")
            if not resp.text:
                # Summarisation failed: read the answer itself, shortened.
                fallback = " ".join(re.split(r"(?<=[.!?])\s+", str(ann.result.get("answer", "")))[:2])
                await self._say(resp, fallback or "The analysis finished. The details are on your screen.", queue)
            queue.put_nowait(None)
            await speaker
        except BaseException:
            speaker.cancel()
            with contextlib.suppress(BaseException):
                await speaker
            raise

    # ------------------------------------------------------------------ speech out

    async def _emit_delta(self, resp: ActiveResponse, text: str) -> None:
        resp.text_parts.append(text)
        await self.events.emit(
            "agent.response.delta",
            AgentResponseDelta(response_id=resp.generation.response_id, generation_id=resp.generation.generation_id, text=text),
            turn_id=resp.turn_id, source=self.foreground.source,
        )

    async def _say(self, resp: ActiveResponse, text: str, queue: asyncio.Queue[str | None] | None = None) -> None:
        """Add deterministic (non-model) speech to the response."""
        if resp.text_parts and not resp.text_parts[-1].endswith(" "):
            text = " " + text
        await self._emit_delta(resp, text)
        if queue is not None:
            resp.sentence_queued = True
            queue.put_nowait(text.strip())

    async def _drain_speech(self, resp: ActiveResponse, sentences: list[str]) -> None:
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        for s in sentences:
            queue.put_nowait(s)
        queue.put_nowait(None)
        await self._speaker(resp, queue)

    async def _filler(self, resp: ActiveResponse, queue: asyncio.Queue[str | None]) -> None:
        """Response-time budget: never leave the user in silence while the model is slow."""
        await asyncio.sleep(self.config.voice.response_budget_ms / 1000)
        if not resp.sentence_queued and self.generations.is_current(resp.generation):
            queue.put_nowait("One moment.")

    async def _speaker(self, resp: ActiveResponse, queue: asyncio.Queue[str | None]) -> None:
        gen = resp.generation
        while True:
            sentence = await queue.get()
            if sentence is None:
                return
            sentence = clean_for_speech(sentence)
            if not sentence or resp.tts_failed or not self.generations.is_current(gen):
                continue
            start_ms = int(resp.sent_ms)
            requested = time.perf_counter()
            first = True
            try:
                async for chunk in self.tts.synthesize(sentence, self._tts_config, gen.response_id):
                    if not self.generations.is_current(gen):
                        STALE_AUDIO_DROPPED.inc()
                        return
                    if first:
                        first = False
                        TTS_FIRST_AUDIO.observe(time.perf_counter() - requested)
                    await self._send_audio(resp, chunk)
            except ProviderError as exc:
                # TTS outage: the response continues as text (spec §16.2).
                resp.tts_failed = True
                await self.provider_error(exc, "text_to_speech")
                continue
            resp.timeline.append((sentence, start_ms, int(resp.sent_ms)))

    async def _send_audio(self, resp: ActiveResponse, pcm: bytes) -> None:
        gen = resp.generation
        if not resp.audio_started:
            resp.audio_started = True
            resp.first_audio_at = time.perf_counter()
            if resp.speech_end_at is not None:
                TIME_TO_FIRST_AUDIO.observe(resp.first_audio_at - resp.speech_end_at)
            await self.events.emit(
                "audio.output.started",
                AudioOutputStarted(response_id=gen.response_id, generation_id=gen.generation_id, format=OUTPUT_AUDIO_FORMAT),
                turn_id=resp.turn_id, source=self.tts.source,
            )
            await self.set_state("speaking")
        for offset in range(0, len(pcm), MAX_OUT_FRAME_BYTES):
            # Checked per frame: a barge-in between frames stops output immediately.
            if not self.generations.is_current(gen):
                STALE_AUDIO_DROPPED.inc()
                return
            part = pcm[offset : offset + MAX_OUT_FRAME_BYTES]
            transport = self.transport
            if transport is not None:
                try:
                    await transport.send_audio(encode_audio_out(gen.generation_id, resp.audio_seq, part))
                except Exception:  # noqa: BLE001 - socket gone; detach handles the rest
                    return
            resp.audio_seq += 1
            resp.sent_ms += len(part) / OUT_BYTES_PER_MS
            self.out_audio_ms += len(part) / OUT_BYTES_PER_MS

    async def _await_playback(self, resp: ActiveResponse) -> None:
        """Audio is sent faster than real time. Stay in ``speaking`` until the user
        has heard it, so a barge-in during playback is still handled as one."""
        if not resp.audio_started or resp.first_audio_at is None:
            return
        gen = resp.generation
        await self.events.emit(
            "audio.output.ended",
            AudioOutputEnded(response_id=gen.response_id, generation_id=gen.generation_id, duration_ms=int(resp.sent_ms)),
            turn_id=resp.turn_id, source=self.tts.source,
        )
        remaining = resp.sent_ms / 1000 - (time.perf_counter() - resp.first_audio_at)
        if remaining > 0 and self.transport is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(resp.playback_done.wait(), remaining + 0.15)

    # ------------------------------------------------------------------ background results

    def _excerpt(self) -> list[ConversationExcerpt]:
        return [ConversationExcerpt(role=t["role"], text=t["text"][:400]) for t in list(self.history)[-6:]]  # type: ignore[arg-type]

    async def _on_task_completed(self, task: TrackedTask, result: dict[str, Any]) -> None:
        if task.kind.value != "research":
            return
        # The application shows the evidence; the voice says the conclusion.
        card: dict[str, Any] = {
            "card_id": f"result-{task.task_id}",
            "title": task.title[:200],
            "body": str(result.get("answer", ""))[:2000],
            "findings": [
                {"claim": str(f.get("claim", ""))[:2000], "evidence": [str(e)[:200] for e in f.get("evidence", [])[:8]]}
                for f in result.get("key_findings", [])[:8]
            ],
            "citations": [
                {k: str(v)[:200] for k, v in c.items() if v is not None and k in ("source_id", "locator", "title", "quote")}
                for c in result.get("citations", [])[:12]
            ],
            "confidence": float(result.get("confidence", 0.5)),
            "task_id": task.task_id,
        }
        if result.get("suggested_follow_up"):
            card["follow_up"] = str(result["suggested_follow_up"])[:2000]
        await self.actions.dispatch("ui.show_card", card, origin="reasoning_agent", task_id=task.task_id, turn_id=task.parent_turn_id)
        for suggestion in result.get("suggested_actions", [])[:4]:
            # Proposals from the Reasoning Agent get exactly the same validation as any other action.
            await self.actions.dispatch(
                str(suggestion.get("name", "")), suggestion.get("payload") or {},
                origin="reasoning_agent", task_id=task.task_id, turn_id=task.parent_turn_id,
            )
        self.recent_results.append({"query": task.query, "answer": str(result.get("answer", ""))})
        self._announcements.append(Announcement("result", task=task, result=result))
        self._maybe_announce()

    async def _on_task_failed(self, task: TrackedTask, error: TaskError) -> None:
        if task.kind.value != "research":
            return
        if error.code == "deadline_exceeded":
            text = "That analysis took too long, so I stopped it. Do you want me to try again?"
        elif error.code == "bus_unavailable":
            return  # already spoken by the turn that tried to delegate
        else:
            text = "I ran into a problem with that request and couldn't finish it. Do you want me to try again?"
        await self.actions.dispatch(
            "notification.show",
            {"level": "error", "title": "Task failed", "message": f"{task.title}: {error.message}"[:2000]},
            origin="system", task_id=task.task_id,
        )
        self._announcements.append(Announcement("failure", text=text, task=task))
        self._maybe_announce()

    async def _on_task_ended(self, task: TrackedTask) -> None:
        await self.actions.cancel_pending_for_task(task.task_id)

    async def _on_tool_approval(self, task: TrackedTask, tool: ToolEvent) -> None:
        async def decide(approved: bool) -> None:
            await self.coordinator.decide_tool(tool.tool_execution_id, task.task_id, approved)

        await self.actions.request_confirmation(
            title=f"Allow {tool.tool_name}?",
            message="The assistant needs your approval before it runs this step.",
            details=tool.arguments_summary,
            kind="tool",
            on_decision=decide,
            task_id=task.task_id,
            turn_id=task.parent_turn_id,
            tool_execution_id=tool.tool_execution_id,
        )
        self._announcements.append(
            Announcement("static", text="I need your approval before I continue. Say yes to confirm, or no to decline.")
        )
        self._maybe_announce()

    def _can_speak(self) -> bool:
        return (
            not self.ended
            and self.transport is not None
            and not self._agent_busy()
            and not self.detector.in_speech
            and not (self._finalize_tasks - {asyncio.current_task()})
        )

    def _maybe_announce(self) -> None:
        """Speak the next queued announcement if the floor is free. Called on every return to idle."""
        if not self._announcements or not self._can_speak():
            return
        ann = self._announcements.popleft()
        reason = "task_result" if ann.kind in ("result", "failure") else "system"
        resp = ActiveResponse(generation=self.generations.begin(), reason=reason, turn_id=None)
        self._active = resp
        self._response_task = asyncio.create_task(self._run_response(resp, lambda r: self._body_announcement(r, ann)))


def _ms(start: float | None, end: float | None) -> int | None:
    if start is None or end is None:
        return None
    return max(int((end - start) * 1000), 0)
