"""Typed adapter interfaces for every model capability (spec §4.1, §4.2, §9, §22.4).

Each adapter wraps one *locally hosted* runtime and normalizes its output.
Provider-specific payloads stop here: nothing above this layer sees them.

Every adapter exposes ``descriptor`` (capabilities, streaming mode, mock flag)
and ``health()`` (ready state, loaded revision, resource usage).
"""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from duplex_contracts.envelope import utcnow
from duplex_contracts.providers import ModelRecord, ProviderDescriptor, ProviderHealth


class ProviderError(Exception):
    """A local inference call failed. ``retryable`` tells the caller whether trying
    the configured *local* fallback or the same endpoint again makes sense."""

    def __init__(self, capability: str, message: str, *, retryable: bool = True, code: str = "provider_error"):
        super().__init__(message)
        self.capability = capability
        self.message = message
        self.retryable = retryable
        self.code = code


class ProviderUnavailable(ProviderError):
    def __init__(self, capability: str, message: str):
        super().__init__(capability, message, retryable=True, code="provider_unavailable")


class Provider(abc.ABC):
    def __init__(self, record: ModelRecord, endpoint: str | None = None, timeout_s: float = 60.0):
        self.record = record
        self.endpoint = endpoint.rstrip("/") if endpoint else None
        self.timeout_s = timeout_s

    @property
    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            provider=self.record.adapter,
            type=self.record.capability,
            model_id=self.record.model_id,
            is_mock=self.record.is_mock,
            is_local=True,
            streaming_mode=self.record.streaming_mode,
            capabilities=self.record.capabilities,
        )

    @property
    def source(self) -> str:
        """Normalized ``source`` label for event envelopes, e.g. ``stt.faster-whisper-base``."""
        prefix = {
            "speech_to_text": "stt",
            "text_to_speech": "tts",
            "speech_to_speech": "v2v",
            "voice_llm": "llm.voice",
            "reasoning_llm": "llm.reasoning",
        }.get(self.record.capability.value, self.record.capability.value)
        return f"{prefix}.{self.record.model_id}"

    def _health(self, healthy: bool, detail: str = "", **extra: Any) -> ProviderHealth:
        return ProviderHealth(
            model_id=self.record.model_id,
            capability=self.record.capability,
            healthy=healthy,
            ready=healthy,
            detail=detail,
            checked_at=utcnow(),
            **extra,
        )

    async def health(self) -> ProviderHealth:
        return self._health(True, "in-process")

    async def close(self) -> None:  # noqa: B027 - optional hook
        return None


# --------------------------------------------------------------------------- STT


@dataclass
class STTStreamConfig:
    language: str = "en"
    sample_rate: int = 16000
    session_id: str = ""


@dataclass
class FinalTranscript:
    text: str
    language: str = "en"
    audio_ms: int = 0
    latency_ms: int = 0


@dataclass
class STTCallbacks:
    on_partial: Callable[[str], Awaitable[None]] | None = None


class STTStream(abc.ABC):
    @abc.abstractmethod
    async def send_audio(self, pcm: bytes) -> None: ...

    @abc.abstractmethod
    async def finish_turn(self) -> FinalTranscript:
        """Signal end of speech and return the final transcript for the turn."""

    @abc.abstractmethod
    async def close(self) -> None: ...


class STTProvider(Provider):
    @abc.abstractmethod
    async def start_stream(self, config: STTStreamConfig, callbacks: STTCallbacks) -> STTStream: ...


# --------------------------------------------------------------------------- TTS


@dataclass
class TTSConfig:
    voice: str = "af_heart"
    language: str = "en"
    speed: float = 1.0
    sample_rate: int = 24000


class TTSProvider(Provider):
    @abc.abstractmethod
    def synthesize(self, text: str, config: TTSConfig, response_id: str) -> AsyncIterator[bytes]:
        """Yield PCM16 mono chunks for one sentence. Stops early once ``cancel`` was called."""

    async def synthesize_stream(
        self, text_stream: AsyncIterator[str], config: TTSConfig, response_id: str
    ) -> AsyncIterator[bytes]:
        async for sentence in text_stream:
            async for chunk in self.synthesize(sentence, config, response_id):
                yield chunk

    @abc.abstractmethod
    async def cancel(self, response_id: str) -> None: ...


# --------------------------------------------------------------------------- LLM


@dataclass
class ChatMessage:
    role: str
    content: str

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


class LLMProvider(Provider):
    @abc.abstractmethod
    def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        purpose: str = "chat",
    ) -> AsyncIterator[str]:
        """Yield text deltas. With ``json_schema`` the output is constrained to that schema."""

    async def complete(self, messages: list[ChatMessage], **kwargs: Any) -> str:
        parts: list[str] = []
        async for delta in self.stream_chat(messages, **kwargs):
            parts.append(delta)
        return "".join(parts)


# --------------------------------------------------------------------------- retrieval


class EmbeddingProvider(Provider):
    @property
    def dimension(self) -> int:
        return int(self.record.settings.get("dimension", 1024))

    @abc.abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class RerankHit:
    index: int
    score: float


class RerankProvider(Provider):
    @abc.abstractmethod
    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankHit]: ...


# --------------------------------------------------------------------------- VAD


class VADStream(abc.ABC):
    """Stateful per-session detector. Feed PCM16 16 kHz; get one speech probability per window."""

    window_ms: int = 32

    @abc.abstractmethod
    def process(self, pcm: bytes) -> list[float]: ...

    def reset(self) -> None:  # noqa: B027 - optional hook
        return None


class VADProvider(Provider):
    @abc.abstractmethod
    def create_stream(self) -> VADStream: ...


# --------------------------------------------------------------------------- native speech-to-speech


@dataclass
class V2VCallbacks:
    """Normalized events a speech-to-speech provider may emit. A provider that
    cannot produce one of these says so in its capabilities instead of faking it."""

    on_audio: Callable[[bytes], Awaitable[None]]
    on_output_transcript: Callable[[str, bool], Awaitable[None]] | None = None
    on_input_transcript: Callable[[str, bool], Awaitable[None]] | None = None
    # Tool calls are *requests*. The platform routes them through the Tool Gateway;
    # the provider never executes anything itself (spec §22.3).
    on_tool_call: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None
    on_response_done: Callable[[], Awaitable[None]] | None = None
    on_error: Callable[[ProviderError], Awaitable[None]] | None = None


@dataclass
class V2VSessionConfig:
    session_id: str
    instructions: str = ""
    voice: str | None = None
    language: str = "en"
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    tools: list[dict[str, Any]] = field(default_factory=list)


class V2VSession(abc.ABC):
    @abc.abstractmethod
    async def send_audio(self, pcm: bytes) -> None: ...

    @abc.abstractmethod
    async def interrupt(self) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...


class V2VProvider(Provider):
    @abc.abstractmethod
    async def open_session(self, config: V2VSessionConfig, callbacks: V2VCallbacks) -> V2VSession: ...
