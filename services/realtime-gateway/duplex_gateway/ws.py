"""WebSocket transport adapter (spec §2.3 #1: transport is separate from intelligence).

This module knows about sockets, frames and authentication. It knows nothing
about speech or agents: it hands validated messages to a session object and
writes whatever the session emits. A WebRTC or telephony adapter would
implement the same three-method ``Transport`` port.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

from duplex_contracts.envelope import EventEnvelope
from duplex_contracts.ws import (
    CLOSE_CAPACITY,
    CLOSE_PROTOCOL_ERROR,
    CLOSE_SESSION_ENDED,
    CLOSE_UNAUTHORIZED,
    FrameError,
    Ping,
    Pong,
    ServerError,
    SessionJoin,
    decode_audio_in,
    parse_client_message,
)
from duplex_core.logging import get_logger
from duplex_core.security import AuthError, verify_session_token
from duplex_core.telemetry import SESSION_CONNECTS
from fastapi import WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from starlette.websockets import WebSocketState

from .registry import SessionGone, SessionRegistry

log = get_logger("ws")

JOIN_TIMEOUT_S = 8
OUTBOUND_QUEUE = 4000
MAX_PROTOCOL_ERRORS = 8


class WsTransport:
    """One writer task per connection: events and audio leave in the order they were produced.

    A client that cannot keep up fills the bounded queue and is disconnected
    rather than allowed to grow server memory without limit (backpressure).
    """

    def __init__(self, ws: WebSocket):
        self._ws = ws
        self._queue: asyncio.Queue[str | bytes | None] = asyncio.Queue(maxsize=OUTBOUND_QUEUE)
        self._writer = asyncio.create_task(self._write_loop())
        self._closed = False

    async def _write_loop(self) -> None:
        try:
            while True:
                item = await self._queue.get()
                if item is None:
                    return
                if isinstance(item, bytes):
                    await self._ws.send_bytes(item)
                else:
                    await self._ws.send_text(item)
        except Exception:  # noqa: BLE001 - socket closed underneath us
            self._closed = True

    def _put(self, item: str | bytes) -> None:
        if self._closed:
            return
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            self._closed = True
            log.warning("ws_backpressure_disconnect")
            asyncio.create_task(self.close(CLOSE_PROTOCOL_ERROR, "client too slow"))

    async def send_event(self, envelope: EventEnvelope) -> None:
        self._put(json.dumps(envelope.to_wire(), separators=(",", ":")))

    async def send_audio(self, frame: bytes) -> None:
        self._put(frame)

    async def send_control(self, message) -> None:
        self._put(message.model_dump_json())

    async def close(self, code: int, reason: str) -> None:
        self._closed = True
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._writer, 2)
        self._writer.cancel()
        if self._ws.application_state != WebSocketState.DISCONNECTED:
            with contextlib.suppress(Exception):
                await self._ws.close(code=code, reason=reason[:120])


async def _reject(ws: WebSocket, code: int, error: ServerError) -> None:
    with contextlib.suppress(Exception):
        await ws.send_text(error.model_dump_json())
        await ws.close(code=code, reason=error.code)


async def realtime_endpoint(ws: WebSocket, registry: SessionRegistry, jwt_secret: str) -> None:
    await ws.accept()
    # ---- 1. authenticate: the first frame must be session.join carrying a client token.
    try:
        raw = await asyncio.wait_for(ws.receive_text(), JOIN_TIMEOUT_S)
        join = parse_client_message(raw)
        if not isinstance(join, SessionJoin):
            raise FrameError("first message must be session.join")
        claims = verify_session_token(jwt_secret, join.token)
    except AuthError as exc:
        SESSION_CONNECTS.labels(result="unauthorized").inc()
        await _reject(ws, CLOSE_UNAUTHORIZED, ServerError(code=exc.code, message=exc.message, retryable=exc.code == "token_expired"))
        return
    except (TimeoutError, FrameError, ValidationError, WebSocketDisconnect, KeyError, RuntimeError) as exc:
        SESSION_CONNECTS.labels(result="protocol_error").inc()
        await _reject(ws, CLOSE_PROTOCOL_ERROR, ServerError(code="join_required", message=f"expected session.join as the first message ({type(exc).__name__})"))
        return

    # ---- 2. bind to the live session.
    try:
        session = await registry.get_or_create(claims)
    except SessionGone as exc:
        SESSION_CONNECTS.labels(result=exc.reason).inc()
        if exc.reason in ("session_limit", "capacity"):
            await _reject(ws, CLOSE_CAPACITY, ServerError(code=exc.reason, retryable=True, message="the live-session limit has been reached; try again when a session ends"))
        else:
            await _reject(ws, CLOSE_SESSION_ENDED, ServerError(code=exc.reason, message="the session does not exist or has ended"))
        return
    except Exception as exc:  # noqa: BLE001 - e.g. a local model adapter could not be built
        SESSION_CONNECTS.labels(result="failed").inc()
        log.exception("session_start_failed", session_id=claims.session_id)
        await _reject(
            ws, CLOSE_PROTOCOL_ERROR,
            ServerError(code=getattr(exc, "code", "session_start_failed"), message=getattr(exc, "message", str(exc))[:300], retryable=True),
        )
        return

    transport = WsTransport(ws)
    try:
        await session.attach(transport, join.last_sequence)
    except Exception:  # noqa: BLE001
        SESSION_CONNECTS.labels(result="failed").inc()
        log.exception("session_attach_failed", session_id=claims.session_id)
        await transport.close(CLOSE_PROTOCOL_ERROR, "attach failed")
        return
    SESSION_CONNECTS.labels(result="ok").inc()

    # ---- 3. pump frames until the socket closes.
    errors = 0
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data is not None:
                try:
                    sequence, pcm = decode_audio_in(data)
                except FrameError as exc:
                    errors += 1
                    await transport.send_control(ServerError(code="bad_audio_frame", message=str(exc)))
                else:
                    await session.on_audio(sequence, pcm)
            elif (text := message.get("text")) is not None:
                try:
                    parsed = parse_client_message(text)
                except (ValidationError, FrameError) as exc:
                    errors += 1
                    detail = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
                    await transport.send_control(ServerError(code="invalid_message", message=str(detail)[:300]))
                else:
                    if isinstance(parsed, Ping):
                        await transport.send_control(Pong(t=parsed.t))
                    elif isinstance(parsed, SessionJoin):
                        await transport.send_control(ServerError(code="already_joined", message="session.join was already processed"))
                    else:
                        await session.on_message(parsed)
            if errors >= MAX_PROTOCOL_ERRORS:
                await transport.close(CLOSE_PROTOCOL_ERROR, "too many protocol errors")
                break
            if session.ended:
                break
    except WebSocketDisconnect:
        pass
    except RuntimeError:
        pass  # receive() after the socket was closed by the session ending
    except Exception:  # noqa: BLE001
        log.exception("ws_loop_failed", session_id=claims.session_id)
    finally:
        await session.detach(transport)
        await transport.close(1000, "closed")
