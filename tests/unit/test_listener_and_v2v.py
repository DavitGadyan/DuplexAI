"""Listener mode (spec §11) and the native speech-to-speech session path (spec §4.2) with the labelled mock provider."""

from __future__ import annotations

import asyncio

import pytest
from duplex_contracts.providers import ConfigurationError
from duplex_contracts.session import SessionMode
from duplex_voice.listener import ListenerSession
from duplex_voice.v2v import NativeV2VSession

from tests.harness import attach_worker, make_rig, make_test_config, silence, tone


async def test_listener_refuses_audio_without_recorded_consent():
    rig = await make_rig(SessionMode.LISTENER, session_cls=ListenerSession, consent={})
    try:
        await rig.mic_on()
        err = await rig.transport.wait_for("error")
        assert err.payload["code"] == "consent_required"
        await rig.feed(tone(400))
        await rig.feed(silence(900))
        await asyncio.sleep(0.05)
        assert "audio.input.started" not in rig.transport.types() and "transcript.final" not in rig.transport.types()
        assert rig.session.in_audio_ms == 0, "audio must not even be counted without consent"
        assert rig.store.audit_log[-1]["action"] == "listener.audio_refused"
    finally:
        await rig.close()


async def test_listener_transcribes_summarises_and_never_speaks():
    config = make_test_config()
    config.tasks.listener_window_segments = 3
    rig = await make_rig(SessionMode.LISTENER, session_cls=ListenerSession, config=config, consent={"listening_consent": True})
    worker = await attach_worker(rig, ingest=False)
    try:
        await rig.mic_on()
        for line in ("We will cap the price increase at fifteen percent", "I need to follow up with finance", "Let's review churn on Friday"):
            await rig.speak(line)
            await rig.transport.wait_for("transcript.final", where=lambda e, line=line: e.payload["text"] == line)
        insight = await rig.transport.wait_for("listener.insight", timeout=8)
        assert insight.payload["summary"] and len(insight.payload["action_items"]) >= 2 and insight.payload["final"] is False
        finals = rig.transport.of("transcript.final")
        assert all(f.payload["speaker_label"] == "speaker_1" for f in finals), "session-level label only"
        assert "speaker.detected" not in rig.transport.types(), "no diarization claim when the STT adapter does not support it"

        # Stopping the microphone asks for a final summary.
        await rig.speak("One more thing about onboarding")
        await rig.mic_off()
        final = await rig.transport.wait_for("listener.insight", where=lambda e: e.payload["final"], timeout=8)
        assert final.payload["summary"]

        assert rig.transport.audio == [], "a listener session never produces audio"
        for forbidden in ("agent.response.started", "audio.output.started"):
            assert forbidden not in rig.transport.types()
        # The only delegated work is transcript analysis, with no tools attached.
        assert {e.payload["kind"] for e in rig.transport.of("agent.delegate")} == {"listener_analysis"}
        assert all(req.input.allowed_tools == [] and req.kind.value == "listener_analysis" for req in rig.bus.published_tasks)
    finally:
        await worker.stop()
        await rig.close()


async def test_native_v2v_session_normalizes_provider_output_and_handles_barge_in():
    # The mock is disabled in the registry by default: enabling it is an explicit act.
    rig = await make_rig(SessionMode.NATIVE_V2V, session_cls=NativeV2VSession, profile_overrides={"v2v": "mock-v2v"}, enable_models=("mock-v2v",))
    try:
        caps = rig.session.capabilities
        assert caps.barge_in and not caps.input_transcription and not caps.tool_calling
        await rig.mic_on()
        await rig.feed(tone(400))
        await rig.feed(silence(700))
        started = await rig.transport.wait_for("audio.output.started")
        assert started.source == "v2v.mock-v2v", "provider payloads are normalized; only a source label leaks through"
        await rig.transport.wait_for("agent.response.completed", where=lambda e: e.payload["status"] == "completed")
        first_gen = started.payload["generation_id"]
        assert rig.transport.audio and {g for g, _, _ in rig.transport.audio} == {first_gen}
        assert "transcript.final" not in rig.transport.types(), "the provider does not transcribe input, and the platform does not pretend it does"

        # Second reply, interrupted by the user.
        await rig.feed(tone(300))
        await rig.feed(silence(700))
        second = await rig.transport.wait_for("audio.output.started", after=started.sequence)
        await rig.feed(tone(400))
        cancelled = await rig.transport.wait_for("audio.output.cancelled")
        assert cancelled.payload["generation_id"] == second.payload["generation_id"] and cancelled.payload["reason"] == "barge_in"
    finally:
        await rig.close()


async def test_v2v_tool_calls_are_refused_and_audited():
    rig = await make_rig(SessionMode.NATIVE_V2V, session_cls=NativeV2VSession, profile_overrides={"v2v": "mock-v2v"}, enable_models=("mock-v2v",))
    try:
        result = await rig.session._on_tool_call("calendar.schedule_review", {"title": "x"})
        assert result["ok"] is False and result["error"]["code"] == "tool_not_permitted"
        assert rig.store.audit_log[-1]["action"] == "tool.rejected"
    finally:
        await rig.close()


async def test_requesting_v2v_without_an_enabled_local_model_is_a_clear_error_or_a_fallback():
    rig = await make_rig(SessionMode.CASCADED)
    try:
        with pytest.raises(ConfigurationError) as exc:
            rig.gateway.resolve_mode(SessionMode.NATIVE_V2V)
        assert exc.value.code == "mode_unavailable" and "v2v" in exc.value.message
        assert rig.gateway.resolve_mode(SessionMode.NATIVE_V2V, fallback=SessionMode.HYBRID)[0] == SessionMode.HYBRID
    finally:
        await rig.close()


async def test_a_disabled_model_cannot_be_started_even_if_a_profile_names_it():
    """The V2V mock ships disabled. Naming it in a profile is not enough to run it."""
    with pytest.raises(ConfigurationError) as exc:
        await make_rig(SessionMode.NATIVE_V2V, session_cls=NativeV2VSession, profile_overrides={"v2v": "mock-v2v"})
    assert exc.value.code == "model_disabled"
