"""Model gateway: registry, profile resolution, capability checks and health (spec §9.3, §22.4-22.6).

One :class:`ModelGateway` per process. It loads ``models/registry.yaml``,
selects models for the active hardware profile, builds adapters lazily, and
answers two questions for the rest of the platform:

* "which provider serves capability X?"  (``provider``)
* "can this session mode run here, and if not, what exactly is missing?" (``resolve_mode``)

There is no hosted fallback anywhere in this module. A missing local model is a
controlled :class:`ConfigurationError` or a configured *local* fallback.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import yaml
from duplex_adapters import Provider, ProviderUnavailable, build_provider
from duplex_contracts.providers import Capability, ConfigurationError, ModelRecord, ProviderHealth
from duplex_contracts.session import SessionMode
from duplex_core.config import PlatformConfig, get_platform_config, get_settings
from duplex_core.logging import get_logger

log = get_logger("model-gateway")

# profile key -> capability it must provide
KEY_CAPABILITY: dict[str, Capability] = {
    "voice_llm": Capability.VOICE_LLM,
    "reasoning_llm": Capability.REASONING_LLM,
    "stt": Capability.SPEECH_TO_TEXT,
    "tts": Capability.TEXT_TO_SPEECH,
    "embeddings": Capability.EMBEDDINGS,
    "reranker": Capability.RERANKER,
    "vad": Capability.VAD,
    "vad_fallback": Capability.VAD,
    "v2v": Capability.SPEECH_TO_SPEECH,
}

MODE_REQUIREMENTS: dict[SessionMode, tuple[str, ...]] = {
    SessionMode.CASCADED: ("vad", "stt", "voice_llm", "tts"),
    SessionMode.HYBRID: ("vad", "stt", "voice_llm", "tts", "reasoning_llm"),
    SessionMode.LISTENER: ("vad", "stt", "reasoning_llm"),
    SessionMode.NATIVE_V2V: ("v2v",),
}


def load_registry(path: str | Path) -> dict[str, ModelRecord]:
    path = Path(path)
    if not path.exists():
        raise ConfigurationError("registry_missing", f"model registry not found at {path}")
    raw = yaml.safe_load(path.read_text()) or {}
    records: dict[str, ModelRecord] = {}
    for item in raw.get("models", []):
        record = ModelRecord.model_validate(item)
        if record.model_id in records:
            raise ConfigurationError("registry_duplicate", f"duplicate model_id '{record.model_id}' in registry")
        records[record.model_id] = record
    return records


class ModelGateway:
    def __init__(
        self,
        records: dict[str, ModelRecord],
        config: PlatformConfig,
        profile: str,
        models_dir: str | None = None,
    ):
        self.records = records
        self.config = config
        self.profile_name = profile
        self.profile = dict(config.profile(profile))
        self.models_dir = models_dir or os.environ.get("DUPLEX_MODELS_PATH", "/models")
        self._providers: dict[str, Provider] = {}
        self._validate_profile()

    @classmethod
    def load(cls, profile: str | None = None) -> ModelGateway:
        settings = get_settings()
        config = get_platform_config()
        return cls(load_registry(settings.duplex_registry), config, profile or settings.duplex_profile)

    # ------------------------------------------------------------------ resolution

    def _validate_profile(self) -> None:
        adapters: dict[str, str] = {}
        for key, model_id in self.profile.items():
            if key not in KEY_CAPABILITY:
                raise ConfigurationError("unknown_profile_key", f"profile '{self.profile_name}' has unknown key '{key}'")
            record = self.records.get(model_id)
            if record is None:
                raise ConfigurationError(
                    "unknown_model",
                    f"profile '{self.profile_name}' maps {key} to '{model_id}', which is not in the registry",
                )
            if record.capability != KEY_CAPABILITY[key]:
                raise ConfigurationError(
                    "capability_mismatch",
                    f"'{model_id}' is a {record.capability.value} model but profile '{self.profile_name}' uses it as {key}",
                )
            adapters[key] = record.adapter
        # Fails closed if a hosted adapter or external endpoint is configured.
        self.config.validate_local_only(adapters)

    def record_for(self, key: str) -> ModelRecord | None:
        model_id = self.profile.get(key)
        return self.records.get(model_id) if model_id else None

    def adapters_in_use(self) -> dict[str, str]:
        return {key: self.records[mid].adapter for key, mid in self.profile.items()}

    def _endpoint(self, record: ModelRecord) -> tuple[str | None, float]:
        if not record.endpoint_key:
            return None, 60.0
        ep = self.config.inference.get(record.endpoint_key)
        if ep is None or not ep.endpoint:
            if record.is_mock:
                return None, 60.0
            raise ConfigurationError(
                "endpoint_missing",
                f"model '{record.model_id}' needs inference.{record.endpoint_key}.endpoint, which is not configured",
            )
        self.config.check_endpoint(record.endpoint_key, ep.endpoint)
        return ep.endpoint, ep.timeout_s

    def provider(self, key: str) -> Any:
        """Return the adapter serving ``key``. Built once per process."""
        if key in self._providers:
            return self._providers[key]
        record = self.record_for(key)
        if record is None:
            raise ConfigurationError(
                "capability_not_configured",
                f"profile '{self.profile_name}' does not configure '{key}'",
                f"Add a {KEY_CAPABILITY.get(key, key)} model for '{key}' to the profile in platform.yaml.",
            )
        endpoint, timeout_s = (None, 60.0) if record.is_mock else self._endpoint(record)
        try:
            provider = build_provider(record, endpoint, timeout_s, self.models_dir)
        except ProviderUnavailable as exc:
            fallback_key = f"{key}_fallback"
            if fallback_key in self.profile:
                # Local fallback only. Logged loudly so it is never silent.
                log.warning("local_fallback_used", capability=key, primary=record.model_id, reason=exc.message,
                            fallback=self.profile[fallback_key])
                provider = self.provider(fallback_key)
            else:
                raise
        self._providers[key] = provider
        return provider

    # ------------------------------------------------------------------ capability checks

    def missing_for_mode(self, mode: SessionMode) -> list[str]:
        missing = []
        for key in MODE_REQUIREMENTS[mode]:
            record = self.record_for(key)
            if record is None or not record.enabled or record.adapter == "not_implemented":
                missing.append(key)
        return missing

    def resolve_mode(
        self, requested: SessionMode, *, fallback: SessionMode | None = None, features: dict[str, bool] | None = None
    ) -> tuple[SessionMode, str | None]:
        """Return ``(effective_mode, fallback_reason)`` or raise an actionable error."""
        missing = self.missing_for_mode(requested)
        effective, reason = requested, None
        if missing:
            if fallback and fallback != requested and not self.missing_for_mode(fallback):
                effective = fallback
                reason = (
                    f"{requested.value} is unavailable in profile '{self.profile_name}' "
                    f"(no enabled local model for: {', '.join(missing)}); using {fallback.value}"
                )
            else:
                raise ConfigurationError(
                    "mode_unavailable",
                    f"mode '{requested.value}' cannot run in profile '{self.profile_name}': "
                    f"no enabled local model for {', '.join(missing)}.",
                    "Enable a local model for that capability, or configure a fallback mode on the agent."
                    + (f" Requested fallback '{fallback.value}' is also unavailable." if fallback else ""),
                )
        self.validate_features(effective, features or {})
        return effective, reason

    def validate_features(self, mode: SessionMode, features: dict[str, bool]) -> None:
        """Check requested features against what the selected providers declare (spec §9.2)."""
        wanted = [name for name, on in features.items() if on]
        if not wanted:
            return
        feature_owner = {
            "speaker_labels": "v2v" if mode == SessionMode.NATIVE_V2V else "stt",
            "language_detection": "v2v" if mode == SessionMode.NATIVE_V2V else "stt",
            "input_transcription": "v2v" if mode == SessionMode.NATIVE_V2V else "stt",
            "output_transcription": "v2v",
            "tool_calling": "v2v" if mode == SessionMode.NATIVE_V2V else "voice_llm",
            "voice_selection": "v2v" if mode == SessionMode.NATIVE_V2V else "tts",
            "barge_in": "v2v" if mode == SessionMode.NATIVE_V2V else "tts",
        }
        for name in wanted:
            key = feature_owner.get(name)
            if key is None:
                raise ConfigurationError("unknown_feature", f"unknown feature '{name}'")
            if mode != SessionMode.NATIVE_V2V and key == "v2v":
                continue  # only meaningful for native speech-to-speech
            record = self.record_for(key)
            if record is None or not getattr(record.capabilities, name, False):
                model = record.model_id if record else "none"
                raise ConfigurationError(
                    "capability_unsupported",
                    f"feature '{name}' was requested but the selected {key} model '{model}' does not support it.",
                    f"Disable '{name}' on the agent, or select a {key} model that declares it.",
                )

    # ------------------------------------------------------------------ introspection

    async def health(self, keys: list[str] | None = None) -> list[ProviderHealth]:
        async def one(key: str) -> ProviderHealth:
            record = self.record_for(key)
            try:
                return await asyncio.wait_for(self.provider(key).health(), 5)
            except Exception as exc:  # noqa: BLE001 - report, never raise from a health sweep
                from duplex_contracts.envelope import utcnow

                return ProviderHealth(
                    model_id=record.model_id if record else key,
                    capability=KEY_CAPABILITY[key],
                    healthy=False,
                    ready=False,
                    detail=getattr(exc, "message", None) or f"{type(exc).__name__}: {exc}",
                    checked_at=utcnow(),
                )

        selected = keys or [k for k in self.profile if not k.endswith("_fallback")]
        return list(await asyncio.gather(*(one(k) for k in selected)))

    def describe(self) -> list[dict[str, Any]]:
        active = {mid: key for key, mid in self.profile.items()}
        out = []
        for record in self.records.values():
            data = record.model_dump(mode="json")
            data["active_as"] = active.get(record.model_id)
            data["profile"] = self.profile_name
            data["weights_present"] = self._weights_present(record)
            out.append(data)
        return out

    def _weights_present(self, record: ModelRecord) -> bool | None:
        if not record.weights_path or not record.files:
            return None
        base = Path(self.models_dir) / record.weights_path
        return all((base / f["name"]).exists() for f in record.files)

    async def close(self) -> None:
        for provider in self._providers.values():
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                pass
        self._providers.clear()
