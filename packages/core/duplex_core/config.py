"""Platform configuration: environment settings plus the local-only deployment policy (spec §22.8).

Two layers:

* :class:`Settings`: process environment (URLs, secrets, profile name).
* :class:`PlatformConfig`: ``infra/config/platform.yaml`` (deployment policy,
  inference endpoints, hardware profiles, voice and task tuning).

``PlatformConfig.validate_local_only`` is the gate that makes hosted inference
impossible to enable by accident: it runs at start-up in every service and in
``scripts/verify_no_external_inference.py``.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from duplex_contracts.providers import ConfigurationError
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

# Hosts of well-known hosted inference vendors. Used only to produce a precise
# error message; the actual rule is the allowlist below, not this denylist.
KNOWN_HOSTED_INFERENCE_HOSTS = (
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.deepgram.com",
    "api.elevenlabs.io",
    "api.cartesia.ai",
    "api.assemblyai.com",
    "api.groq.com",
    "api.mistral.ai",
    "api.cohere.com",
    "openrouter.ai",
    "api.together.xyz",
    "speech.platform.bing.com",
)

HOSTED_ADAPTER_PREFIX = "hosted:"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    duplex_profile: str = "mock"
    duplex_config: str = str(REPO_ROOT / "infra" / "config" / "platform.yaml")
    duplex_registry: str = str(REPO_ROOT / "models" / "registry.yaml")
    duplex_jwt_secret: str = ""
    duplex_log_level: str = "INFO"
    duplex_log_transcripts: bool = False
    duplex_public_ws_url: str = "ws://127.0.0.1:8080/v1/realtime"
    duplex_cors_origins: str = "http://127.0.0.1:3100,http://localhost:3100"
    duplex_service_name: str = "duplex"

    database_url: str = "postgresql+asyncpg://duplex:duplex@localhost:5432/duplex"
    redis_url: str = "redis://localhost:6379/0"
    nats_url: str = "nats://localhost:4222"

    otel_exporter_otlp_endpoint: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()


class DeploymentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = "self_hosted"
    external_model_apis: bool = False
    runtime_model_downloads: bool = False
    external_telemetry: bool = False
    hosted_fallbacks: bool = False
    # Extra hostnames explicitly approved as internal inference endpoints.
    allowed_inference_hosts: list[str] = Field(default_factory=list)


class EndpointConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str | None = None
    timeout_s: float = 60.0


class VoiceTuning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vad_threshold: float = 0.5
    min_speech_ms: int = 120
    # Longer than min_speech_ms on purpose: a cough or echo should not cut the agent off.
    barge_in_min_speech_ms: int = 220
    endpoint_silence_ms: int = 700
    max_turn_ms: int = 30_000
    pre_roll_ms: int = 300
    idle_timeout_s: int = 600
    # If the dialogue model has produced no speakable text by then, a canned
    # acknowledgement is spoken so the user is never left in silence.
    response_budget_ms: int = 6_000
    max_history_turns: int = 10
    max_say_chars: int = 600
    default_voice: str = "af_heart"
    default_language: str = "en"


class TaskTuning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_deadline_ms: int = 90_000
    max_concurrent_per_session: int = 3
    worker_concurrency: int = 2
    approval_timeout_ms: int = 60_000
    max_deliver: int = 3
    cancel_grace_ms: int = 5_000
    progress_spoken: bool = False
    listener_window_segments: int = 6
    listener_window_seconds: int = 45


class ReasoningTuning(BaseModel):
    """Prompt budget of the Reasoning Agent. Smaller on slow hardware: prompt size is
    what dominates latency when the reasoning model runs on CPU."""

    model_config = ConfigDict(extra="forbid")

    max_passages: int = 6
    max_passage_chars: int = 700
    max_search_queries: int = 3
    plan_max_tokens: int = 300
    # The result schema is sized so that its longest valid output fits in the token
    # budget: a truncated JSON document is a failed task, not a short answer.
    answer_max_chars: int = 1200
    max_findings: int = 4
    result_max_tokens: int = 1300


class SessionTuning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_ttl_s: int = 900
    recovery_window_s: int = 60
    max_sessions_total: int = 8
    max_sessions_per_org: int = 4
    max_app_events_per_minute: int = 120


class RetentionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_days: int = 30
    sweep_interval_s: int = 3600


class PlatformConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment: DeploymentConfig = Field(default_factory=DeploymentConfig)
    inference: dict[str, EndpointConfig] = Field(default_factory=dict)
    # profile name -> capability key -> model_id from models/registry.yaml
    profiles: dict[str, dict[str, str]] = Field(default_factory=dict)
    voice: VoiceTuning = Field(default_factory=VoiceTuning)
    tasks: TaskTuning = Field(default_factory=TaskTuning)
    reasoning: ReasoningTuning = Field(default_factory=ReasoningTuning)
    # profile name -> partial overrides of voice / tasks / reasoning / sessions for that hardware profile
    profile_tuning: dict[str, dict[str, dict[str, Any]]] = Field(default_factory=dict)
    sessions: SessionTuning = Field(default_factory=SessionTuning)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)

    # ------------------------------------------------------------------ policy

    def is_internal_host(self, host: str | None) -> bool:
        """An inference host is internal if it is a single-label service name,
        loopback, a private/link-local address, or explicitly allowlisted."""
        if not host:
            return False
        host = host.lower().strip("[]")
        if host in {h.lower() for h in self.deployment.allowed_inference_hosts}:
            return True
        if host == "localhost" or host.endswith(".localhost") or host == "host.docker.internal":
            return True
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            # Not an IP: accept only single-label names (Docker / Kubernetes
            # service names). Anything with a dot is a public-style FQDN.
            return "." not in host or host.endswith((".internal", ".local", ".svc", ".svc.cluster.local"))
        return ip.is_loopback or ip.is_private or ip.is_link_local

    def check_endpoint(self, key: str, endpoint: str | None) -> None:
        if not endpoint:
            return
        parsed = urlparse(endpoint)
        host = parsed.hostname
        if parsed.scheme not in {"http", "https", "ws", "wss", "unix"}:
            raise ConfigurationError(
                "invalid_inference_endpoint", f"inference.{key}.endpoint has unsupported scheme: {endpoint}"
            )
        if self.deployment.external_model_apis:
            return
        if not self.is_internal_host(host):
            vendor = " (a hosted inference vendor)" if host in KNOWN_HOSTED_INFERENCE_HOSTS else ""
            raise ConfigurationError(
                "external_inference_host",
                f"inference.{key}.endpoint points at '{host}'{vendor}, but deployment.external_model_apis is false.",
                "Use a locally hosted model server, or add the host to deployment.allowed_inference_hosts "
                "if it is a private endpoint you control.",
            )

    def validate_local_only(self, adapters_in_use: dict[str, str] | None = None) -> None:
        """Fail closed if anything would send inference outside the deployment."""
        d = self.deployment
        if not d.external_model_apis:
            if d.hosted_fallbacks:
                raise ConfigurationError(
                    "hosted_fallback_enabled",
                    "deployment.hosted_fallbacks is true while external_model_apis is false.",
                    "Set hosted_fallbacks to false. Local fallbacks are configured per agent instead.",
                )
            for key, adapter in (adapters_in_use or {}).items():
                if adapter.startswith(HOSTED_ADAPTER_PREFIX):
                    raise ConfigurationError(
                        "hosted_provider_enabled",
                        f"'{key}' uses hosted adapter '{adapter}' while deployment.external_model_apis is false.",
                        "Select a local adapter for this capability in the active profile.",
                    )
        for key, ep in self.inference.items():
            self.check_endpoint(key, ep.endpoint)

    def profile(self, name: str) -> dict[str, str]:
        if name not in self.profiles:
            raise ConfigurationError(
                "unknown_profile",
                f"profile '{name}' is not defined in platform.yaml",
                f"Available profiles: {', '.join(sorted(self.profiles)) or 'none'}",
            )
        return self.profiles[name]


def load_platform_config(path: str | Path | None = None, profile: str | None = None) -> PlatformConfig:
    """Load platform.yaml. When ``profile`` is given, its ``profile_tuning`` overrides are applied."""
    path = Path(path or get_settings().duplex_config)
    if not path.exists():
        raise ConfigurationError("config_missing", f"platform config not found at {path}")
    data: dict[str, Any] = yaml.safe_load(path.read_text()) or {}
    for section, overrides in ((data.get("profile_tuning") or {}).get(profile or "", {}) or {}).items():
        if section not in ("voice", "tasks", "reasoning", "sessions"):
            raise ConfigurationError("invalid_profile_tuning", f"profile_tuning.{profile}.{section} is not a tunable section")
        data[section] = {**(data.get(section) or {}), **overrides}
    return PlatformConfig.model_validate(data)


@lru_cache
def get_platform_config() -> PlatformConfig:
    cfg = load_platform_config(profile=get_settings().duplex_profile)
    cfg.validate_local_only()
    return cfg
