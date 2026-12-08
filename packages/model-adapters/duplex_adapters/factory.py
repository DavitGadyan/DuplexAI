"""Adapter factory. Maps a registry record's ``adapter`` name to an implementation.

Only local adapters are registered. A ``hosted:*`` adapter name is refused here
as well as by config validation, so a hosted provider cannot be reached even if
someone edits the registry by hand.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from duplex_contracts.providers import Capability, ConfigurationError, ModelRecord

from .base import Provider


def _llm(record, endpoint, timeout_s, models_dir):
    from .llm.openai_compat import OpenAICompatLLM

    return OpenAICompatLLM(record, endpoint, timeout_s)


def _mock(record, endpoint, timeout_s, models_dir):
    cap = record.capability
    if cap in (Capability.VOICE_LLM, Capability.REASONING_LLM):
        from .llm.mock import MockLLM

        return MockLLM(record, endpoint, timeout_s)
    if cap == Capability.SPEECH_TO_TEXT:
        from .stt.providers import MockSTT

        return MockSTT(record, endpoint, timeout_s)
    if cap == Capability.TEXT_TO_SPEECH:
        from .tts.providers import MockTTS

        return MockTTS(record, endpoint, timeout_s)
    if cap == Capability.EMBEDDINGS:
        from .embeddings.providers import MockEmbeddings

        return MockEmbeddings(record, endpoint, timeout_s)
    if cap == Capability.RERANKER:
        from .rerankers.providers import MockReranker

        return MockReranker(record, endpoint, timeout_s)
    if cap == Capability.SPEECH_TO_SPEECH:
        from .v2v.providers import MockV2V

        return MockV2V(record, endpoint, timeout_s)
    raise ConfigurationError("no_mock_adapter", f"no mock adapter for capability {cap.value}")


def _embeddings(record, endpoint, timeout_s, models_dir):
    from .embeddings.providers import OpenAICompatEmbeddings

    return OpenAICompatEmbeddings(record, endpoint, timeout_s)


def _rerank(record, endpoint, timeout_s, models_dir):
    from .rerankers.providers import LlamaCppReranker

    return LlamaCppReranker(record, endpoint, timeout_s)


def _whisper(record, endpoint, timeout_s, models_dir):
    from .stt.providers import WhisperWsSTT

    return WhisperWsSTT(record, endpoint, timeout_s)


def _kokoro(record, endpoint, timeout_s, models_dir):
    from .tts.providers import KokoroHttpTTS

    return KokoroHttpTTS(record, endpoint, timeout_s)


def _silero(record, endpoint, timeout_s, models_dir):
    from .vad.providers import SileroOnnxVAD

    return SileroOnnxVAD(record, endpoint, timeout_s, models_dir)


def _webrtc(record, endpoint, timeout_s, models_dir):
    from .vad.providers import WebRtcVAD

    return WebRtcVAD(record, endpoint, timeout_s, models_dir)


def _energy(record, endpoint, timeout_s, models_dir):
    from .vad.providers import EnergyVAD

    return EnergyVAD(record, endpoint, timeout_s, models_dir)


ADAPTERS: dict[str, Callable[[ModelRecord, str | None, float, str | None], Any]] = {
    "openai_compat": _llm,
    "openai_compat_embeddings": _embeddings,
    "llama_cpp_rerank": _rerank,
    "whisper_ws": _whisper,
    "kokoro_http": _kokoro,
    "silero_onnx": _silero,
    "webrtc": _webrtc,
    "energy": _energy,
    "mock": _mock,
}


def build_provider(
    record: ModelRecord, endpoint: str | None = None, timeout_s: float = 60.0, models_dir: str | None = None
) -> Provider:
    if record.adapter.startswith("hosted:"):
        raise ConfigurationError(
            "hosted_provider_disabled",
            f"model '{record.model_id}' uses hosted adapter '{record.adapter}'; hosted inference is not available.",
            "Select a locally hosted model for this capability.",
        )
    if not record.enabled:
        raise ConfigurationError(
            "model_disabled",
            f"model '{record.model_id}' is disabled in the registry.",
            "Enable it in models/registry.yaml or choose another model in the active profile.",
        )
    builder = ADAPTERS.get(record.adapter)
    if builder is None:
        raise ConfigurationError(
            "adapter_not_implemented",
            f"model '{record.model_id}' needs adapter '{record.adapter}', which is not implemented.",
            f"Implemented adapters: {', '.join(sorted(ADAPTERS))}",
        )
    return builder(record, endpoint, timeout_s, models_dir)
