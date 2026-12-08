"""Contract tests (spec §21.3 step 2): event catalogue, envelope, WebSocket protocol,
session and task state machines, generated schemas."""

from __future__ import annotations

import json

import pytest
from duplex_agent_contracts import (
    TASK_TRANSITIONS,
    InvalidTaskTransition,
    ReasoningResult,
    TaskRequest,
    TaskStatus,
    VoiceRoute,
    assert_task_transition,
    voice_decision_schema,
)
from duplex_contracts import (
    EVENT_SPECS,
    EventEnvelope,
    SessionStatus,
    assert_session_transition,
    validate_payload,
)
from duplex_contracts.actions import APP_EVENT_NAMES, DEFAULT_ACTIONS
from duplex_contracts.events import BINARY_FRAME_EVENTS, UnknownEventType
from duplex_contracts.session import SESSION_TRANSITIONS, InvalidTransition
from duplex_contracts.ws import (
    FrameError,
    SessionJoin,
    TextInput,
    decode_audio_in,
    decode_audio_out,
    encode_audio_in,
    encode_audio_out,
    parse_client_message,
)
from duplex_core import ids
from pydantic import ValidationError

SPEC_EVENTS = """
session.created session.connected session.reconnected session.ended transport.error
audio.input.started audio.input.ended audio.output.started audio.output.ended audio.output.cancelled
speech.started speech.stopped transcript.partial transcript.final speaker.detected
turn.started turn.completed agent.response.started agent.response.delta agent.response.completed agent.interrupted
agent.delegate task.queued task.started task.progress task.completed task.failed task.cancelled
tool.requested tool.approved tool.started tool.completed tool.failed
agent.action app.event app.action.completed app.action.failed
""".split()


def test_every_event_in_the_spec_is_in_the_catalogue():
    missing = [e for e in SPEC_EVENTS if e not in EVENT_SPECS]
    assert missing == []
    # Audio chunks are binary frames, deliberately not JSON events on the durable log.
    assert BINARY_FRAME_EVENTS == {"audio.input.chunk", "audio.output.chunk"}
    assert not BINARY_FRAME_EVENTS & set(EVENT_SPECS)


def test_durability_classification():
    for ephemeral in ("transcript.partial", "agent.response.delta", "agent.state"):
        assert EVENT_SPECS[ephemeral].durable is False
    for durable in ("transcript.final", "task.completed", "agent.action", "tool.requested", "agent.interrupted", "task.superseded"):
        assert EVENT_SPECS[durable].durable is True


def test_payloads_are_validated_against_the_catalogue():
    ok = validate_payload("transcript.final", {"text": "hi", "is_final": True})
    assert ok["language"] == "en" and ok["speaker_label"] is None
    with pytest.raises(ValidationError):
        validate_payload("transcript.final", {"text": "hi"})  # is_final missing
    with pytest.raises(ValidationError):
        validate_payload("audio.output.cancelled", {"response_id": "r", "generation_id": 1, "reason": "because"})
    with pytest.raises(UnknownEventType):
        validate_payload("made.up", {})


def test_envelope_matches_the_spec_shape():
    env = EventEnvelope(
        event_id=ids.event_id(), event_type="transcript.partial", organization_id="org_1", project_id="proj_1",
        session_id="session_1", conversation_id="conv_1", turn_id="turn_1", sequence=42, source="stt.x", payload={},
    )
    wire = env.to_wire()
    for key in ("event_id", "event_type", "schema_version", "organization_id", "project_id", "session_id", "conversation_id",
                "turn_id", "task_id", "sequence", "timestamp", "source", "payload"):
        assert key in wire
    assert wire["type"] == wire["event_type"] and wire["schema_version"] == "1.0" and wire["task_id"] is None
    assert wire["timestamp"].endswith("Z") or "+00:00" in wire["timestamp"]


def test_ids_are_prefixed_unique_and_time_ordered():
    made = [ids.event_id() for _ in range(2000)]
    assert len(set(made)) == len(made) and made == sorted(made)
    assert ids.session_id().startswith("session_") and ids.task_id().startswith("task_") and len(ids.ulid()) == 26


def test_client_messages_are_strictly_validated():
    assert isinstance(parse_client_message('{"type":"session.join","token":"t","last_sequence":3}'), SessionJoin)
    assert isinstance(parse_client_message('{"type":"text.input","text":"hi"}'), TextInput)
    for bad in (
        '{"type":"text.input","text":""}',                      # empty
        '{"type":"text.input","text":"hi","extra":1}',          # unknown field
        '{"type":"eval","code":"alert(1)"}',                    # unknown type: there is no "run code" message
        '{"type":"app.event","name":"app.made_up","payload":{}}',
        '{"type":"session.join","token":"t","last_sequence":-1}',
        '{"type":"audio.start","format":{"sample_rate":44100}}',
    ):
        with pytest.raises(ValidationError):
            parse_client_message(bad)
    with pytest.raises(FrameError):
        parse_client_message('{"type":"text.input","text":"' + "x" * 70000 + '"}')
    assert set(APP_EVENT_NAMES) == {
        "app.page_changed", "app.user_selection", "app.form_updated", "app.context_updated",
        "app.user_confirmed", "app.user_rejected", "app.action_completed", "app.action_failed",
    }


def test_binary_audio_frames_round_trip_and_reject_garbage():
    pcm = b"\x01\x02" * 320
    assert decode_audio_in(encode_audio_in(7, pcm)) == (7, pcm)
    assert decode_audio_out(encode_audio_out(3, 9, pcm)) == (3, 9, pcm)
    for bad in (b"", b"\x02\x00\x00\x00\x01ab", encode_audio_in(1, b"\x00"), b"\x01" + b"\x00" * 40000):
        with pytest.raises(FrameError):
            decode_audio_in(bad)


def test_session_state_machine_matches_the_spec_diagram():
    S = SessionStatus
    for a, b in ((S.CREATED, S.CONNECTING), (S.CONNECTING, S.ACTIVE), (S.CONNECTING, S.FAILED), (S.ACTIVE, S.RECONNECTING),
                 (S.RECONNECTING, S.ACTIVE), (S.ACTIVE, S.ENDING), (S.ACTIVE, S.FAILED), (S.ENDING, S.COMPLETED)):
        assert_session_transition(a, b)
    for a, b in ((S.COMPLETED, S.ACTIVE), (S.FAILED, S.ACTIVE), (S.CREATED, S.ACTIVE), (S.ENDING, S.ACTIVE)):
        with pytest.raises(InvalidTransition):
            assert_session_transition(a, b)
    assert SESSION_TRANSITIONS[S.COMPLETED] == frozenset() and SESSION_TRANSITIONS[S.FAILED] == frozenset()


def test_task_state_machine_matches_the_spec_diagram():
    T = TaskStatus
    for a, b in ((T.QUEUED, T.RUNNING), (T.QUEUED, T.CANCELLED), (T.RUNNING, T.WAITING_FOR_TOOL), (T.WAITING_FOR_TOOL, T.RUNNING),
                 (T.RUNNING, T.COMPLETED), (T.RUNNING, T.FAILED), (T.RUNNING, T.CANCELLATION_REQUESTED), (T.CANCELLATION_REQUESTED, T.CANCELLED)):
        assert_task_transition(a, b)
    for terminal in (T.COMPLETED, T.FAILED, T.CANCELLED):
        assert TASK_TRANSITIONS[terminal] == frozenset()
    for a, b in ((T.COMPLETED, T.RUNNING), (T.CANCELLED, T.RUNNING), (T.QUEUED, T.COMPLETED), (T.CANCELLATION_REQUESTED, T.COMPLETED)):
        with pytest.raises(InvalidTaskTransition):
            assert_task_transition(a, b)


def test_task_request_carries_every_required_identifier():
    schema = TaskRequest.model_json_schema()
    for field in ("task_id", "session_id", "conversation_id", "task_version", "correlation_id", "idempotency_key", "deadline_ms"):
        assert field in schema["required"] or field in schema["properties"]
    key = TaskRequest.make_idempotency_key("session_1", "turn_1", "task_1", 2)
    assert key == "session_1-turn_1-task_1-v2"
    with pytest.raises(ValidationError):
        ReasoningResult.model_validate({"answer": "x", "confidence": 1.7})


def test_voice_decision_schema_orders_route_before_say_and_limits_routes():
    schema = voice_decision_schema([VoiceRoute.ANSWER, VoiceRoute.DELEGATE], ["reports"])
    assert list(schema["properties"]) == ["route", "say", "query", "target"]
    assert schema["properties"]["route"]["enum"] == ["answer", "delegate"]
    assert schema["properties"]["target"]["enum"] == ["", "reports"] and schema["additionalProperties"] is False


def test_default_actions_cover_the_spec_and_are_closed_schemas():
    names = {a.name for a in DEFAULT_ACTIONS}
    assert names == {"ui.show_card", "ui.update_component", "ui.navigate", "ui.highlight", "ui.open_modal", "ui.populate_form",
                     "ui.request_confirmation", "workflow.start", "workflow.cancel", "notification.show"}
    for action in DEFAULT_ACTIONS:
        assert action.payload_schema["additionalProperties"] is False, action.name
        if action.kind == "side_effect":
            assert action.requires_confirmation, f"{action.name} is consequential and must require confirmation"
        json.dumps(action.payload_schema)
