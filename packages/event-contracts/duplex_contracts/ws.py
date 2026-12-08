"""WebSocket protocol (spec §13.3).

Text frames carry JSON. Client-to-server messages are the discriminated union
:data:`ClientMessage`. Server-to-client text frames are event envelopes
(``EventEnvelope.to_wire()``) plus the two control messages below.

Binary frames carry audio only:

==========  =====================================================
direction   layout (big-endian)
==========  =====================================================
client→srv  ``0x01`` | u32 sequence | PCM16 mono 16 kHz samples
srv→client  ``0x02`` | u32 generation_id | u32 sequence | PCM16 mono 24 kHz samples
==========  =====================================================

``generation_id`` increases every time the agent's speech is cancelled or
replaced. A client must drop any output frame whose generation is lower than
the highest one it has seen announced in ``audio.output.started`` or
``audio.output.cancelled`` (spec §8.3: reject stale chunks).
"""

from __future__ import annotations

import struct
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .session import AudioFormat

AUDIO_IN = 0x01
AUDIO_OUT = 0x02
_IN_HEADER = struct.Struct(">BI")
_OUT_HEADER = struct.Struct(">BII")

# 1 MiB of text or 1 second of 16 kHz audio is far above anything legitimate.
MAX_TEXT_MESSAGE_BYTES = 64 * 1024
MAX_AUDIO_FRAME_BYTES = 32 * 1024
MAX_TEXT_INPUT_CHARS = 2000


class FrameError(ValueError):
    pass


def encode_audio_in(sequence: int, pcm: bytes) -> bytes:
    return _IN_HEADER.pack(AUDIO_IN, sequence & 0xFFFFFFFF) + pcm


def decode_audio_in(frame: bytes) -> tuple[int, bytes]:
    if len(frame) < _IN_HEADER.size or frame[0] != AUDIO_IN:
        raise FrameError("not an audio input frame")
    if len(frame) > MAX_AUDIO_FRAME_BYTES:
        raise FrameError("audio frame too large")
    body = frame[_IN_HEADER.size :]
    if len(body) % 2:
        raise FrameError("pcm16 payload has odd length")
    return _IN_HEADER.unpack_from(frame)[1], body


def encode_audio_out(generation_id: int, sequence: int, pcm: bytes) -> bytes:
    return _OUT_HEADER.pack(AUDIO_OUT, generation_id & 0xFFFFFFFF, sequence & 0xFFFFFFFF) + pcm


def decode_audio_out(frame: bytes) -> tuple[int, int, bytes]:
    if len(frame) < _OUT_HEADER.size or frame[0] != AUDIO_OUT:
        raise FrameError("not an audio output frame")
    _, generation_id, sequence = _OUT_HEADER.unpack_from(frame)
    return generation_id, sequence, frame[_OUT_HEADER.size :]


# --------------------------------------------------------------------------- client -> server


class _ClientBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionJoin(_ClientBase):
    """First message on every connection. Authenticates and (re)joins the session."""

    type: Literal["session.join"]
    token: str
    # Highest sequence the client already processed. Durable events after it are replayed.
    last_sequence: int | None = Field(default=None, ge=0)


class AudioStart(_ClientBase):
    type: Literal["audio.start"]
    format: AudioFormat = Field(default_factory=AudioFormat)


class AudioStop(_ClientBase):
    type: Literal["audio.stop"]


class TextInput(_ClientBase):
    """A typed user turn. Same path as a final transcript; used for accessibility and tests."""

    type: Literal["text.input"]
    text: str = Field(min_length=1, max_length=MAX_TEXT_INPUT_CHARS)


class AppEventMessage(_ClientBase):
    type: Literal["app.event"]
    event_id: str | None = None
    name: Literal[
        "app.page_changed",
        "app.user_selection",
        "app.form_updated",
        "app.context_updated",
        "app.user_confirmed",
        "app.user_rejected",
        "app.action_completed",
        "app.action_failed",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


class TaskCancel(_ClientBase):
    type: Literal["task.cancel"]
    task_id: str


class PlaybackProgress(_ClientBase):
    """How much of a response the user actually heard. Lets an interrupted turn
    be stored with only the spoken part (spec §8.3 step 5)."""

    type: Literal["playback.progress"]
    response_id: str
    generation_id: int
    played_ms: int = Field(ge=0)
    ended: bool = False


class Ping(_ClientBase):
    type: Literal["ping"]
    t: float | None = None


ClientMessage = Annotated[
    SessionJoin | AudioStart | AudioStop | TextInput | AppEventMessage | TaskCancel | PlaybackProgress | Ping,
    Field(discriminator="type"),
]

client_message_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def parse_client_message(raw: str | bytes) -> ClientMessage:
    if len(raw) > MAX_TEXT_MESSAGE_BYTES:
        raise FrameError("message too large")
    return client_message_adapter.validate_json(raw)


# --------------------------------------------------------------------------- server -> client control


class Pong(BaseModel):
    type: Literal["pong"] = "pong"
    t: float | None = None


class ServerError(BaseModel):
    """Protocol-level failure outside any session stream (bad token, malformed frame).
    In-session failures are ``error`` / ``transport.error`` events instead."""

    type: Literal["server.error"] = "server.error"
    code: str
    message: str
    retryable: bool = False


# WebSocket close codes used by the gateway.
CLOSE_UNAUTHORIZED = 4401
CLOSE_SESSION_ENDED = 4408
CLOSE_PROTOCOL_ERROR = 4400
CLOSE_REPLACED = 4409
# Admission control: the deployment or the organisation is at its live-session limit. Retry later.
CLOSE_CAPACITY = 4429
