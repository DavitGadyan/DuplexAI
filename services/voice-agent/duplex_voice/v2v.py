"""Native speech-to-speech session (spec §4.2).

The provider does perception, dialogue and audio generation. The platform still
owns everything around it: normalized events, generation IDs that reject stale
audio, barge-in, the capability checks made at session creation, and the Tool
Gateway for any tool call the provider requests.

The only provider in this build is the labelled mock. The two-agent structure
is preserved: a V2V provider replaces the cascaded pipeline inside Agent 1, not
the Reasoning Agent.
"""

from __future__ import annotations

import time
from typing import Any

from duplex_adapters import ProviderError, V2VCallbacks, V2VSessionConfig
from duplex_adapters import V2VSession as ProviderSession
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
    Transcript,
)
from duplex_contracts.session import OUTPUT_AUDIO_FORMAT
from duplex_contracts.ws import AudioStart, AudioStop, ClientMessage, TextInput, encode_audio_out
from duplex_core.logging import get_logger

from .base import BaseSession, SessionContext, SessionDeps
from .turns import Generation, GenerationTracker, TurnDetector, TurnSignal

log = get_logger("v2v-session")
OUT_BYTES_PER_MS = OUTPUT_AUDIO_FORMAT.sample_rate * 2 // 1000


class NativeV2VSession(BaseSession):
    mode_label = "native_v2v"

    def __init__(self, ctx: SessionContext, deps: SessionDeps):
        super().__init__(ctx, deps)
        voice = self.config.voice
        self.generations = GenerationTracker()
        self.detector = TurnDetector(
            threshold=voice.vad_threshold, min_speech_ms=voice.min_speech_ms,
            barge_in_min_speech_ms=voice.barge_in_min_speech_ms, endpoint_silence_ms=voice.endpoint_silence_ms,
        )
        self.provider = None
        self.vad_stream = None
        self._psession: ProviderSession | None = None
        self._gen: Generation | None = None
        self._seq = 0
        self._sent_ms = 0.0
        self._text = ""
        self._first_audio_at: float | None = None
        self._in_frames = 0

    async def start(self) -> None:
        self.provider = self.deps.gateway.provider("v2v")
        self.vad_stream = self.deps.gateway.provider("vad").create_stream()
        await super().start()

    @property
    def capabilities(self):
        return self.provider.descriptor.capabilities

    async def on_detached(self) -> None:
        await self._cancel_output("superseded")
        await self._close_provider()

    async def on_ending(self, reason: str) -> None:
        await self._cancel_output("session_ended")
        await self._close_provider()

    async def _close_provider(self) -> None:
        psession, self._psession = self._psession, None
        if psession is not None:
            try:
                await psession.close()
            except Exception:  # noqa: BLE001
                pass

    async def on_client_message(self, msg: ClientMessage) -> None:
        if isinstance(msg, AudioStart):
            try:
                self._psession = await self.provider.open_session(
                    V2VSessionConfig(
                        session_id=self.identity.session_id, instructions=self.ctx.agent.persona or "",
                        voice=self.ctx.voice, language=self.ctx.language,
                    ),
                    V2VCallbacks(
                        on_audio=self._on_provider_audio,
                        on_output_transcript=self._on_output_transcript,
                        on_input_transcript=self._on_input_transcript if self.capabilities.input_transcription else None,
                        on_tool_call=self._on_tool_call,
                        on_response_done=self._on_response_done,
                        on_error=self._on_provider_error,
                    ),
                )
            except ProviderError as exc:
                await self.provider_error(exc, "speech_to_speech")
                return
            self._audio_on = True
            self.detector.reset()
            self.vad_stream.reset()
            await self.events.emit("audio.input.started", AudioInputStarted(format=msg.format), source="client")
            await self.set_state("listening")
        elif isinstance(msg, AudioStop):
            if self._audio_on:
                self._audio_on = False
                await self.events.emit(
                    "audio.input.ended", AudioInputEnded(frames=self._in_frames, duration_ms=int(self.in_audio_ms)), source="client"
                )
                await self._close_provider()
        elif isinstance(msg, TextInput):
            await self.emit_error(
                "unsupported_in_mode", "text input is not available in native speech-to-speech mode", component="speech_to_speech"
            )

    async def on_audio(self, sequence: int, pcm: bytes) -> None:
        if not self._audio_on or self._psession is None or self.ended:
            return
        self._touch()
        self._in_frames += 1
        self.in_audio_ms += len(pcm) / 32
        # The platform's own VAD decides barge-in, so behaviour is the same across providers.
        for prob in self.vad_stream.process(pcm):
            if self.detector.on_window(prob, agent_busy=self._gen is not None) == TurnSignal.SPEECH_START and self._gen is not None:
                if self.capabilities.barge_in:
                    await self._psession.interrupt()
                await self._cancel_output("barge_in")
        try:
            await self._psession.send_audio(pcm)
        except ProviderError as exc:
            await self.provider_error(exc, "speech_to_speech")

    # ------------------------------------------------------------------ provider callbacks (normalized)

    async def _begin(self) -> Generation:
        self._gen = self.generations.begin()
        self._seq, self._sent_ms, self._text, self._first_audio_at = 0, 0.0, "", None
        # The provider has decided the user's turn is over. Its endpointing may be faster than
        # ours, so start listening for a *new* utterance now: otherwise speech that begins
        # during the reply would be read as the old turn continuing and never barge in.
        self.detector.reset()
        await self.events.emit(
            "agent.response.started",
            AgentResponseStarted(response_id=self._gen.response_id, generation_id=self._gen.generation_id),
            source=self.provider.source,
        )
        return self._gen

    async def _on_provider_audio(self, pcm: bytes) -> None:
        gen = self._gen or await self._begin()
        if self._first_audio_at is None:
            self._first_audio_at = time.perf_counter()
            await self.events.emit(
                "audio.output.started",
                AudioOutputStarted(response_id=gen.response_id, generation_id=gen.generation_id, format=OUTPUT_AUDIO_FORMAT),
                source=self.provider.source,
            )
            await self.set_state("speaking")
        if not self.generations.is_current(gen):
            return  # late audio from a cancelled response
        if self.transport is not None:
            await self.transport.send_audio(encode_audio_out(gen.generation_id, self._seq, pcm))
        self._seq += 1
        self._sent_ms += len(pcm) / OUT_BYTES_PER_MS
        self.out_audio_ms += len(pcm) / OUT_BYTES_PER_MS

    async def _on_output_transcript(self, text: str, final: bool) -> None:
        gen = self._gen or await self._begin()
        self._text = text if final else self._text + text
        await self.events.emit(
            "agent.response.delta",
            AgentResponseDelta(response_id=gen.response_id, generation_id=gen.generation_id, text=text),
            source=self.provider.source,
        )

    async def _on_input_transcript(self, text: str, final: bool) -> None:
        await self.events.emit(
            "transcript.final" if final else "transcript.partial",
            Transcript(text=text, language=self.ctx.language, is_final=final), source=self.provider.source,
        )

    async def _on_tool_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        # Tool calls from a speech model are never executed directly (spec §22.3).
        # This build has no V2V provider that can call tools, so the request is refused and audited.
        await self.store.audit("speech_to_speech", "tool.rejected", name[:120], "tool_not_permitted", {"arguments_keys": sorted(arguments)[:20]})
        return {"ok": False, "error": {"code": "tool_not_permitted", "message": "tool calls are not enabled for this provider"}}

    async def _on_response_done(self) -> None:
        gen = self._gen
        if gen is None or not self.generations.is_current(gen):
            return
        await self.events.emit(
            "audio.output.ended",
            AudioOutputEnded(response_id=gen.response_id, generation_id=gen.generation_id, duration_ms=int(self._sent_ms)),
            source=self.provider.source,
        )
        await self.events.emit(
            "agent.response.completed",
            AgentResponseCompleted(response_id=gen.response_id, generation_id=gen.generation_id, text=self._text, status="completed"),
            source=self.provider.source,
        )
        self.generations.finish(gen)
        self._gen = None
        await self.set_state("listening" if self._audio_on else "idle")

    async def _on_provider_error(self, exc: ProviderError) -> None:
        await self.provider_error(exc, "speech_to_speech")

    async def _cancel_output(self, reason: str) -> None:
        gen, self._gen = self._gen, None
        if gen is None:
            return
        self.generations.invalidate()
        played = int(min((time.perf_counter() - self._first_audio_at) * 1000, self._sent_ms)) if self._first_audio_at else 0
        if self._first_audio_at is not None:
            await self.events.emit(
                "audio.output.cancelled",
                AudioOutputCancelled(response_id=gen.response_id, generation_id=gen.generation_id, reason=reason),  # type: ignore[arg-type]
            )
        await self.events.emit(
            "agent.interrupted",
            AgentInterrupted(
                response_id=gen.response_id, generation_id=gen.generation_id, spoken_text="", played_ms=played,
                reason="barge_in" if reason == "barge_in" else "superseded",
            ),
        )
        await self.events.emit(
            "agent.response.completed",
            AgentResponseCompleted(response_id=gen.response_id, generation_id=gen.generation_id, text="", status="interrupted"),
        )
        await self.set_state("listening" if self._audio_on else "idle")
