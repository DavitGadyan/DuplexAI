"""Voice vertical slice against mock adapters: turn-taking, streaming speech,
barge-in, stale audio rejection, provider failure handling, reconnect and replay."""

from __future__ import annotations

import asyncio

import pytest
from duplex_contracts.session import SessionMode

from tests.harness import RecordingTransport, make_rig, silence, tone


@pytest.fixture
async def rig():
    r = await make_rig(SessionMode.CASCADED, tts_ms_per_char=55)
    yield r
    await r.close()


async def test_spoken_turn_produces_transcripts_response_and_audio(rig):
    await rig.mic_on()
    await rig.speak("hello")
    await rig.transport.wait_for("agent.response.completed")
    await rig.idle()

    types = rig.transport.types()
    for expected in (
        "audio.input.started", "speech.started", "turn.started", "transcript.partial", "speech.stopped",
        "transcript.final", "turn.completed", "agent.response.started", "agent.response.delta",
        "audio.output.started", "audio.output.ended", "agent.response.completed",
    ):
        assert expected in types, f"missing {expected}"
    assert types.index("speech.started") < types.index("speech.stopped") < types.index("transcript.final")
    assert rig.transport.last("transcript.final").payload["text"] == "hello"
    done = rig.transport.last("agent.response.completed").payload
    assert done["status"] == "completed" and done["text"] == "Hello! How can I help?"
    assert done["metrics"]["time_to_first_audio_ms"] is not None
    assert rig.transport.audio, "no audio reached the client"

    # Sequences are strictly increasing; durable events are persisted, ephemeral ones are not.
    seqs = [e.sequence for e in rig.transport.events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    await rig.events.flush()
    stored = {e.event_type for e in rig.store.events}
    assert "transcript.final" in stored and "agent.response.completed" in stored
    assert "transcript.partial" not in stored and "agent.response.delta" not in stored and "agent.state" not in stored


async def test_text_input_follows_the_same_path(rig):
    await rig.text("hello")
    done = await rig.transport.wait_for("agent.response.completed")
    assert done.payload["text"] == "Hello! How can I help?"
    assert rig.transport.last("transcript.final").source == "client.text"
    turns = sorted(rig.store.turns.values(), key=lambda t: t["id"])
    assert [t["role"] for t in turns] == ["user", "assistant"]


async def test_barge_in_cancels_speech_and_no_stale_audio_follows(rig):
    await rig.mic_on()
    long_reply = "This is a deliberately long reply. " * 8
    await rig.text(f"[[say:{long_reply}]]")
    started = await rig.transport.wait_for("audio.output.started")
    old_generation = started.payload["generation_id"]
    await asyncio.sleep(0.9)  # let about half of the first sentence "play"

    rig.stt.script("hello")
    await rig.feed(tone(400))  # user starts talking over the agent
    cancelled = await rig.transport.wait_for("audio.output.cancelled")
    assert cancelled.payload["reason"] == "barge_in" and cancelled.payload["generation_id"] == old_generation
    audio_count_at_cancel = len(rig.transport.audio)

    interrupted = await rig.transport.wait_for("agent.interrupted")
    assert 0 < interrupted.payload["played_ms"] < len(long_reply) * 55
    spoken = interrupted.payload["spoken_text"]
    assert spoken and len(spoken) < len(long_reply.strip()), "interrupted turn must keep only what was heard"

    await rig.feed(silence(900))
    await rig.transport.wait_for("agent.response.completed", where=lambda e: e.payload["status"] == "completed")
    await rig.idle()

    # No frame of the cancelled generation was sent after the cancel event.
    late = [g for g, _, _ in rig.transport.audio[audio_count_at_cancel:] if g <= old_generation]
    assert late == []
    new_generations = {g for g, _, _ in rig.transport.audio[audio_count_at_cancel:]}
    assert new_generations and min(new_generations) > old_generation

    statuses = [e.payload["status"] for e in rig.transport.of("agent.response.completed")]
    assert statuses == ["interrupted", "completed"]
    await rig.events.flush()
    assistant = [t for t in rig.store.turns.values() if t["role"] == "assistant"]
    assert {t["status"] for t in assistant} == {"interrupted", "completed"}
    assert next(t for t in assistant if t["status"] == "interrupted")["text"] == spoken


async def test_short_noise_during_agent_speech_does_not_interrupt(rig):
    await rig.mic_on()
    await rig.text("[[say:" + "A fairly long reply that keeps going. " * 2 + "]]")
    await rig.transport.wait_for("audio.output.started")
    await rig.feed(tone(100))  # shorter than barge_in_min_speech_ms
    await rig.feed(silence(200))
    done = await rig.transport.wait_for("agent.response.completed")
    assert done.payload["status"] == "completed"
    assert "audio.output.cancelled" not in rig.transport.types()


async def test_stt_outage_is_visible_and_the_session_recovers(rig):
    await rig.mic_on()
    rig.stt.fail_next = True
    await rig.speak("hello")
    err = await rig.transport.wait_for("error")
    assert err.payload["component"] == "speech_to_text" and err.payload["retryable"] is True
    await rig.idle()
    # The next utterance works.
    await rig.speak("hello")
    done = await rig.transport.wait_for("agent.response.completed")
    assert done.payload["text"] == "Hello! How can I help?"


async def test_tts_outage_falls_back_to_a_text_response(rig):
    rig.tts.fail_next = True
    await rig.text("hello")
    done = await rig.transport.wait_for("agent.response.completed")
    assert done.payload["text"] == "Hello! How can I help?"  # text still delivered
    assert rig.transport.last("error").payload["component"] == "text_to_speech"
    assert rig.transport.audio == []


async def test_reconnect_replays_missed_durable_events(rig):
    await rig.text("hello")
    await rig.transport.wait_for("agent.response.completed")
    await rig.idle()
    seen = rig.transport.events[2].sequence  # pretend the client only processed the first few

    await rig.session.detach(rig.transport)
    second = RecordingTransport()
    await rig.session.attach(second, last_sequence=seen)

    await rig.events.flush()
    expected = [e.sequence for e in rig.store.events if e.sequence > seen and e.event_type != "session.reconnected"]
    replayed = [e.sequence for e in second.events if e.event_type not in ("session.reconnected", "agent.state")]
    assert replayed == expected and replayed, "replay must contain exactly the missed durable events, in order"
    reconnected = second.last("session.reconnected").payload
    assert reconnected["resumed"] is True and reconnected["replayed_from"] == seen

    # The session still works on the new connection.
    rig.transport = second
    await rig.text("hello")
    await second.wait_for("agent.response.completed", after=second.last("session.reconnected").sequence)


async def test_recovery_window_expiry_ends_the_session():
    from tests.harness import make_test_config

    config = make_test_config()
    config.sessions.recovery_window_s = 0
    rig = await make_rig(SessionMode.CASCADED, config=config)
    await rig.session.detach(rig.transport)
    await asyncio.sleep(0.05)
    assert rig.session.ended
    assert rig.store.session["status"] == "completed" and rig.store.session["end_reason"] == "recovery_window_expired"
    await rig.gateway.close()


async def test_mic_closed_mid_utterance_ends_the_turn(rig):
    await rig.mic_on()
    rig.stt.script("hello")
    await rig.feed(tone(400))
    await rig.mic_off()
    final = await rig.transport.wait_for("transcript.final")
    assert final.payload["text"] == "hello"
    await rig.transport.wait_for("agent.response.completed")
