"""Local-only policy (spec §22.8), capability validation (§9.2), log redaction and profile consistency."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from duplex_contracts.providers import Capability, ConfigurationError, ModelRecord
from duplex_contracts.session import SessionMode
from duplex_core.config import REPO_ROOT, PlatformConfig, load_platform_config
from duplex_core.logging import make_redactor
from duplex_models import ModelGateway, load_registry

PLATFORM = REPO_ROOT / "infra" / "config" / "platform.yaml"
REGISTRY = REPO_ROOT / "models" / "registry.yaml"


def config() -> PlatformConfig:
    return load_platform_config(PLATFORM)


def test_shipped_config_is_local_only_and_valid():
    cfg = config()
    d = cfg.deployment
    assert (d.mode, d.external_model_apis, d.runtime_model_downloads, d.external_telemetry, d.hosted_fallbacks) == (
        "self_hosted", False, False, False, False)
    cfg.validate_local_only()
    for profile in cfg.profiles:
        ModelGateway(load_registry(REGISTRY), cfg, profile)  # raises on any inconsistency


@pytest.mark.parametrize("endpoint", [
    "https://api.openai.com/v1", "https://api.anthropic.com", "https://generativelanguage.googleapis.com/v1beta",
    "wss://api.deepgram.com/v1/listen", "https://api.elevenlabs.io/v1", "https://example.com/v1", "http://8.8.8.8:8000/v1",
])
def test_external_inference_endpoint_fails_validation(endpoint):
    cfg = config()
    cfg.inference["voice_llm"].endpoint = endpoint
    with pytest.raises(ConfigurationError) as exc:
        cfg.validate_local_only()
    assert exc.value.code == "external_inference_host" and "external_model_apis is false" in exc.value.message


@pytest.mark.parametrize("endpoint", [
    "http://llm-voice:8001/v1", "http://localhost:8001/v1", "http://127.0.0.1:8001/v1", "http://10.0.3.7:8000/v1",
    "http://192.168.1.20:8000", "http://vllm.inference.svc.cluster.local:8000/v1", "ws://stt:8003",
])
def test_internal_endpoints_are_accepted(endpoint):
    cfg = config()
    cfg.inference["voice_llm"].endpoint = endpoint
    cfg.validate_local_only()


def test_hosted_adapter_or_hosted_fallback_fails_closed():
    cfg = config()
    with pytest.raises(ConfigurationError) as exc:
        cfg.validate_local_only({"voice_llm": "hosted:openai"})
    assert exc.value.code == "hosted_provider_enabled"
    cfg.deployment.hosted_fallbacks = True
    with pytest.raises(ConfigurationError) as exc:
        cfg.validate_local_only()
    assert exc.value.code == "hosted_fallback_enabled"
    # The factory refuses too, even if someone edits the registry by hand.
    from duplex_adapters import build_provider

    record = ModelRecord(model_id="x", capability=Capability.VOICE_LLM, model_family="x", checkpoint="x", model_revision="x",
                         weights_path="", runtime="http", adapter="hosted:anything")
    with pytest.raises(ConfigurationError) as exc:
        build_provider(record)
    assert exc.value.code == "hosted_provider_disabled"


def test_no_adapter_in_the_codebase_targets_a_hosted_vendor():
    from duplex_adapters import ADAPTERS
    from duplex_core.config import KNOWN_HOSTED_INFERENCE_HOSTS

    assert not [name for name in ADAPTERS if name.startswith("hosted")]
    source = "\n".join(p.read_text() for p in (REPO_ROOT / "packages" / "model-adapters").rglob("*.py"))
    assert not [host for host in KNOWN_HOSTED_INFERENCE_HOSTS if host in source]
    env_example = (REPO_ROOT / ".env.example").read_text()
    assert not re.search(r"(OPENAI|ANTHROPIC|GEMINI|GOOGLE|DEEPGRAM|ELEVENLABS|CARTESIA|ASSEMBLYAI)_API_KEY", env_example)


def test_mode_resolution_reports_exactly_what_is_missing_and_applies_local_fallback():
    gw = ModelGateway(load_registry(REGISTRY), config(), "mock")
    assert gw.resolve_mode(SessionMode.HYBRID) == (SessionMode.HYBRID, None)
    with pytest.raises(ConfigurationError) as exc:
        gw.resolve_mode(SessionMode.NATIVE_V2V)
    assert exc.value.code == "mode_unavailable" and "v2v" in exc.value.message and exc.value.hint
    effective, reason = gw.resolve_mode(SessionMode.NATIVE_V2V, fallback=SessionMode.CASCADED)
    assert effective == SessionMode.CASCADED and "native_v2v is unavailable" in reason
    with pytest.raises(ConfigurationError) as exc:
        gw.resolve_mode(SessionMode.LISTENER, features={"speaker_labels": True})
    assert exc.value.code == "capability_unsupported" and "speaker_labels" in exc.value.message


def test_disabled_and_unimplemented_models_cannot_be_built():
    from duplex_adapters import build_provider

    records = load_registry(REGISTRY)
    with pytest.raises(ConfigurationError) as exc:
        build_provider(records["moshi"])
    assert exc.value.code == "model_disabled"
    enabled = records["qwen3-asr"].model_copy(update={"enabled": True})
    with pytest.raises(ConfigurationError) as exc:
        build_provider(enabled)
    assert exc.value.code == "adapter_not_implemented"


def test_registry_records_are_complete_and_honest():
    records = load_registry(REGISTRY)
    for r in records.values():
        assert r.commercial_use_reviewed is False, f"{r.model_id}: only a human review may set this"
        if r.is_mock:
            assert "MOCK" in r.notes, f"{r.model_id}: mocks must be labelled"
            continue
        if not r.enabled or not r.files:
            continue
        assert r.model_revision not in ("", "unpinned", "main", "latest"), r.model_id
        assert r.license_weights != "verify" and r.license_url, r.model_id
        assert all(f["size"] > 0 for f in r.files), r.model_id
    # Whisper and Kokoro must not be labelled as natively streaming.
    assert records["faster-whisper-base"].streaming_mode == "adapter_chunked"
    assert records["kokoro-82m-fp32"].streaming_mode == "sentence_chunked"
    assert records["mock-v2v"].enabled is False


def test_profile_env_files_agree_with_the_registry_and_platform_config():
    cfg, records = config(), load_registry(REGISTRY)
    for name in ("cpu-dev", "gpu-16g", "gpu-24g"):
        env = dict(
            line.split("=", 1) for line in (REPO_ROOT / "infra" / "docker" / "profiles" / f"{name}.env").read_text().splitlines()
            if line and not line.startswith("#")
        )
        profile = cfg.profiles[name]
        assert env["DUPLEX_PROFILE"] == name
        for key, env_id, env_file in (("voice_llm", "VOICE_LLM_MODEL_ID", "VOICE_LLM_FILE"), ("reasoning_llm", "REASONING_LLM_MODEL_ID", "REASONING_LLM_FILE"),
                                      ("embeddings", "EMBEDDINGS_MODEL_ID", "EMBEDDINGS_FILE"), ("reranker", "RERANKER_MODEL_ID", "RERANKER_FILE")):
            record = records[profile[key]]
            assert env[env_id] == record.model_id, f"{name}: {env_id}"
            assert env[env_file] == f"{record.weights_path}/{record.files[0]['name']}", f"{name}: {env_file}"
        stt, tts = records[profile["stt"]], records[profile["tts"]]
        assert (env["STT_MODEL_ID"], env["STT_MODEL_DIR"]) == (stt.model_id, stt.weights_path)
        assert (env["STT_DEVICE"], env["STT_COMPUTE_TYPE"]) == (stt.settings["device"], stt.settings["compute_type"])
        assert (env["TTS_MODEL_ID"], env["TTS_MODEL_DIR"], env["TTS_MODEL_FILE"]) == (tts.model_id, tts.weights_path, tts.settings["model_file"])
        assert ("cuda" in env["LLAMA_IMAGE"]) == name.startswith("gpu")


def test_compose_keeps_model_servers_on_an_internal_network_with_no_published_ports():
    compose = yaml.safe_load((REPO_ROOT / "infra" / "docker" / "compose.yaml").read_text())
    assert compose["networks"]["inference"]["internal"] is True and compose["networks"]["backend"]["internal"] is True
    published = {name for name, svc in compose["services"].items() if svc.get("ports")}
    assert published == {"api", "web", "prometheus", "grafana"}
    for name in ("llm-voice", "llm-reasoning", "embeddings", "reranker", "stt", "tts"):
        svc = compose["services"][name]
        assert svc["networks"] == ["inference"], f"{name} must only be on the internal inference network"
        assert any(str(v).endswith(":/models:ro") for v in svc["volumes"]), f"{name} must mount weights read-only"
    for name in published:
        assert all(str(p).startswith("127.0.0.1:") for p in compose["services"][name]["ports"]), f"{name} must bind to loopback only"
    dockerfile = (REPO_ROOT / "infra" / "docker" / "python.Dockerfile").read_text()
    assert "HF_HUB_OFFLINE=1" in dockerfile


def test_logs_redact_audio_secrets_and_transcripts_by_default():
    redact = make_redactor(log_transcripts=False)
    event = redact(None, "info", {
        "event": "turn", "session_id": "session_1", "text": "my card number is 4111", "audio": b"\x00" * 640, "pcm": [1, 2, 3],
        "client_token": "eyJhbGciOi", "api_key": "dpx_abc_secret", "Authorization": "Bearer x",
        "nested": {"transcript": "hello there", "password": "hunter2", "count": 3}, "messages": [{"role": "user", "content": "secret plan"}],
        "frame": bytearray(b"\x01\x02"), "duration_ms": 120,
    })
    dumped = json.dumps(event, default=str)
    for leaked in ("4111", "hunter2", "dpx_abc_secret", "eyJhbGciOi", "hello there", "secret plan", "Bearer x"):
        assert leaked not in dumped
    assert event["text"] == "[redacted len=22]" and event["audio"] == "[bytes 640]" and event["nested"]["count"] == 3
    assert event["session_id"] == "session_1" and event["duration_ms"] == 120
    # Transcripts can be enabled explicitly; secrets and audio stay redacted regardless.
    verbose = make_redactor(log_transcripts=True)(None, "info", {"event": "x", "text": "hello", "api_key": "k", "audio": b"\x00"})
    assert verbose["text"] == "hello" and verbose["api_key"] == "[redacted]" and verbose["audio"] == "[bytes 1]"


def test_model_scripts_do_not_download_at_application_start():
    """Weights are fetched only by scripts/setup_models.py. No service module calls a hub download."""
    offenders = []
    for path in list((REPO_ROOT / "services").rglob("*.py")) + list((REPO_ROOT / "packages").rglob("*.py")):
        text = Path(path).read_text()
        if re.search(r"snapshot_download|hf_hub_download|from_pretrained\(", text):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == []
    assert "local_files_only=True" in (REPO_ROOT / "services" / "stt-server" / "duplex_stt_server" / "app.py").read_text()


def test_reasoning_result_always_fits_its_token_budget():
    """A result cut off at max_tokens is invalid JSON and fails the task, so every
    profile's schema limits must fit inside that profile's token budget."""
    from duplex_reasoning.graph import result_worst_case_tokens

    for profile in (None, *config().profiles):
        tuning = load_platform_config(PLATFORM, profile=profile).reasoning
        assert result_worst_case_tokens(tuning) <= tuning.result_max_tokens, f"profile {profile}: schema can exceed the token budget"
