"""Provider capability model (spec §9.2) and model registry record (spec §22.6)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Capability(StrEnum):
    SPEECH_TO_TEXT = "speech_to_text"
    TEXT_TO_SPEECH = "text_to_speech"
    SPEECH_TO_SPEECH = "speech_to_speech"
    VOICE_LLM = "voice_llm"
    REASONING_LLM = "reasoning_llm"
    EMBEDDINGS = "embeddings"
    RERANKER = "reranker"
    VAD = "vad"


class ProviderCapabilities(BaseModel):
    """What an adapter can actually do. The runtime validates requested features
    against this and returns actionable configuration errors instead of pretending."""

    model_config = ConfigDict(extra="forbid")

    streaming_input: bool = False
    streaming_output: bool = False
    input_transcription: bool = False
    output_transcription: bool = False
    tool_calling: bool = False
    barge_in: bool = False
    voice_selection: bool = False
    speaker_labels: bool = False
    language_detection: bool = False
    structured_output: bool = False
    turn_detection: bool = False


# How "streaming" is really achieved. Stated explicitly so nothing claims native
# streaming when the adapter is chunking (spec §22.3).
StreamingMode = Literal["native", "adapter_chunked", "sentence_chunked", "none"]


class ProviderDescriptor(BaseModel):
    provider: str
    type: Capability
    model_id: str
    is_mock: bool = False
    is_local: bool = True
    streaming_mode: StreamingMode = "none"
    capabilities: ProviderCapabilities = Field(default_factory=ProviderCapabilities)


class ModelRecord(BaseModel):
    """One entry of ``models/registry.yaml`` and one row of ``model_registry``."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    model_id: str
    capability: Capability
    model_family: str
    checkpoint: str
    # Hugging Face repo + pinned commit, or a release tag for GitHub-hosted files.
    source_repo: str | None = None
    model_revision: str
    files: list[dict[str, Any]] = Field(default_factory=list)
    weights_path: str
    runtime: str
    runtime_version: str = "unpinned"
    quantization: str = "none"
    license_code: str = "verify"
    license_weights: str = "verify"
    license_url: str | None = None
    # A human decision. Never set to true by automation (spec §22.9).
    commercial_use_reviewed: bool = False
    languages_tested: list[str] = Field(default_factory=list)
    streaming_mode: StreamingMode = "none"
    hardware_profiles: list[str] = Field(default_factory=list)
    adapter: str
    endpoint_key: str | None = None
    capabilities: ProviderCapabilities = Field(default_factory=ProviderCapabilities)
    settings: dict[str, Any] = Field(default_factory=dict)
    measured_latency: dict[str, Any] = Field(default_factory=dict)
    evaluation_score: float | None = None
    last_evaluated_at: datetime | None = None
    is_mock: bool = False
    enabled: bool = True
    notes: str = ""


class ProviderHealth(BaseModel):
    model_id: str
    capability: Capability
    healthy: bool
    ready: bool
    detail: str = ""
    latency_ms: int | None = None
    loaded_revision: str | None = None
    resource_usage: dict[str, Any] = Field(default_factory=dict)
    checked_at: datetime


class ConfigurationError(Exception):
    """Raised when requested features do not match provider capabilities or local-only policy."""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}
