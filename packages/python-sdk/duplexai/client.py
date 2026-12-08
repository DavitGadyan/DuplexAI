"""Thin Python client for the DuplexAI REST API and realtime WebSocket.

Server-side use only: it holds an organisation API key. Business logic and
orchestration stay in the platform; this client only speaks the protocol.

    client = DuplexClient("http://127.0.0.1:8080", api_key)
    session = await client.create_session(project_id=..., agent_id=..., mode="hybrid")
    async with client.connect(session) as rt:
        await rt.send_text("Compare the last three quarterly reports")
        done = await rt.wait_for("task.completed", timeout=120)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import struct
import time
from collections.abc import Callable
from typing import Any

import httpx

AUDIO_IN, AUDIO_OUT = 0x01, 0x02


class DuplexApiError(Exception):
    def __init__(self, status: int, code: str, message: str, hint: str = ""):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint


class RealtimeConnection:
    """One WebSocket connection to a session. Applies the stale-audio rule on receive:
    frames from a cancelled or superseded generation are dropped, never surfaced."""

    def __init__(self, url: str, token: str, last_sequence: int | None = None):
        self._url = url
        self._token = token
        self._last_sequence = last_sequence
        self._ws = None
        self._reader: asyncio.Task | None = None
        self._cond = asyncio.Condition()
        self._audio_seq = 0
        self.events: list[dict[str, Any]] = []
        # event_id -> time.perf_counter() when the event arrived (for latency measurements).
        self.received_at: dict[str, float] = {}
        self.control: list[dict[str, Any]] = []
        # (generation_id, sequence, pcm) for frames that were accepted.
        self.audio: list[tuple[int, int, bytes]] = []
        self.stale_audio_dropped = 0
        self.last_sequence = last_sequence or 0
        self.active_generation: int | None = None
        self.min_generation = 0
        self.closed: tuple[int | None, str | None] | None = None
        self._seen_ids: set[str] = set()

    async def __aenter__(self) -> RealtimeConnection:
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def connect(self) -> None:
        import websockets

        self._ws = await websockets.connect(self._url, max_size=2**21, open_timeout=10)
        join: dict[str, Any] = {"type": "session.join", "token": self._token}
        if self._last_sequence is not None:
            join["last_sequence"] = self._last_sequence
        await self._ws.send(json.dumps(join))
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        import websockets

        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    self._on_audio(raw)
                    continue
                msg = json.loads(raw)
                async with self._cond:
                    if "event_id" in msg:
                        if msg["event_id"] in self._seen_ids:
                            continue  # duplicate delivery (replay overlap): ignore
                        self._seen_ids.add(msg["event_id"])
                        self._track_generation(msg)
                        self.last_sequence = max(self.last_sequence, msg["sequence"])
                        self.received_at[msg["event_id"]] = time.perf_counter()
                        self.events.append(msg)
                    else:
                        self.control.append(msg)
                    self._cond.notify_all()
        except websockets.ConnectionClosed as exc:
            self.closed = (exc.rcvd.code, exc.rcvd.reason) if exc.rcvd else (None, None)
        finally:
            if self.closed is None:
                self.closed = (getattr(self._ws, "close_code", None), getattr(self._ws, "close_reason", None))
            async with self._cond:
                self._cond.notify_all()

    def _track_generation(self, msg: dict[str, Any]) -> None:
        kind, payload = msg["event_type"], msg.get("payload", {})
        if kind == "audio.output.started":
            self.active_generation = payload["generation_id"]
        elif kind == "audio.output.cancelled":
            self.min_generation = max(self.min_generation, payload["generation_id"] + 1)
            if self.active_generation == payload["generation_id"]:
                self.active_generation = None

    def _on_audio(self, frame: bytes) -> None:
        if len(frame) < 9 or frame[0] != AUDIO_OUT:
            return
        _, generation, sequence = struct.unpack_from(">BII", frame)
        if generation < self.min_generation:
            self.stale_audio_dropped += 1
            return
        self.audio.append((generation, sequence, frame[9:]))

    # ------------------------------------------------------------------ send

    async def _send(self, message: dict[str, Any]) -> None:
        await self._ws.send(json.dumps(message))

    async def send_text(self, text: str) -> None:
        await self._send({"type": "text.input", "text": text})

    async def send_app_event(self, name: str, payload: dict[str, Any] | None = None) -> None:
        await self._send({"type": "app.event", "name": name, "payload": payload or {}})

    async def start_audio(self) -> None:
        await self._send({"type": "audio.start", "format": {"encoding": "pcm16", "sample_rate": 16000, "channels": 1, "frame_ms": 20}})

    async def stop_audio(self) -> None:
        await self._send({"type": "audio.stop"})

    async def send_audio(self, pcm: bytes) -> None:
        await self._ws.send(struct.pack(">BI", AUDIO_IN, self._audio_seq & 0xFFFFFFFF) + pcm)
        self._audio_seq += 1

    async def stream_pcm(self, pcm: bytes, *, frame_ms: int = 20, realtime: bool = True) -> None:
        """Send PCM16 mono 16 kHz audio in frames, paced like a microphone by default."""
        step = 16000 * 2 * frame_ms // 1000
        for i in range(0, len(pcm), step):
            await self.send_audio(pcm[i : i + step].ljust(step, b"\x00"))
            if realtime:
                await asyncio.sleep(frame_ms / 1000)

    async def cancel_task(self, task_id: str) -> None:
        await self._send({"type": "task.cancel", "task_id": task_id})

    async def confirm(self, action_id: str, approved: bool = True) -> None:
        await self.send_app_event("app.user_confirmed" if approved else "app.user_rejected", {"action_id": action_id})

    async def ping(self) -> None:
        await self._send({"type": "ping"})

    async def send_raw(self, data: str | bytes) -> None:
        await self._ws.send(data)

    # ------------------------------------------------------------------ receive helpers

    def of(self, event_type: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["event_type"] == event_type]

    def types(self) -> list[str]:
        return [e["event_type"] for e in self.events]

    async def wait_for(
        self, event_type: str, *, where: Callable[[dict[str, Any]], bool] | None = None, after: int = 0, timeout: float = 15.0
    ) -> dict[str, Any]:
        def find() -> dict[str, Any] | None:
            return next(
                (e for e in self.events if e["event_type"] == event_type and e["sequence"] > after and (where is None or where(e))), None
            )

        async def waiter() -> dict[str, Any]:
            async with self._cond:
                while True:
                    found = find()
                    if found is not None:
                        return found
                    if self.closed is not None:
                        raise ConnectionError(f"connection closed {self.closed} while waiting for {event_type}")
                    await self._cond.wait()

        try:
            return await asyncio.wait_for(waiter(), timeout)
        except TimeoutError:
            raise TimeoutError(f"no '{event_type}' within {timeout}s; last events: {self.types()[-20:]}") from None

    async def wait_control(self, kind: str, timeout: float = 5.0) -> dict[str, Any]:
        async def waiter() -> dict[str, Any]:
            async with self._cond:
                while True:
                    found = next((c for c in self.control if c.get("type") == kind), None)
                    if found is not None:
                        return found
                    if self.closed is not None:
                        raise ConnectionError(f"connection closed {self.closed}")
                    await self._cond.wait()

        return await asyncio.wait_for(waiter(), timeout)

    async def wait_closed(self, timeout: float = 5.0) -> tuple[int | None, str | None]:
        async def waiter():
            async with self._cond:
                while self.closed is None:
                    await self._cond.wait()
            return self.closed

        return await asyncio.wait_for(waiter(), timeout)

    async def close(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._reader is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(self._reader, 3)


class DuplexClient:
    def __init__(self, base_url: str, api_key: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.base_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = await self._http.request(method, path, **kwargs)
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {})
            except ValueError:
                err = {}
            raise DuplexApiError(resp.status_code, err.get("code", "http_error"), err.get("message", resp.text[:200]), err.get("hint", ""))
        return resp.json() if resp.content else None

    # sessions
    async def create_session(self, *, project_id: str, agent_id: str, mode: str = "hybrid", context: dict[str, Any] | None = None,
                             consent: dict[str, Any] | None = None, language: str = "en", voice: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"project_id": project_id, "agent_id": agent_id, "mode": mode, "context": context or {},
                                "voice": {"language": language, "voice": voice}}
        if consent:
            body["consent"] = consent
        return await self.request("POST", "/v1/sessions", json=body)

    async def get_session(self, session_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/v1/sessions/{session_id}")

    async def list_sessions(self, **params: Any) -> list[dict[str, Any]]:
        return await self.request("GET", "/v1/sessions", params=params)

    async def create_token(self, session_id: str) -> dict[str, Any]:
        return await self.request("POST", f"/v1/sessions/{session_id}/token")

    async def end_session(self, session_id: str) -> dict[str, Any]:
        return await self.request("POST", f"/v1/sessions/{session_id}/end")

    async def delete_session(self, session_id: str) -> None:
        await self.request("DELETE", f"/v1/sessions/{session_id}")

    async def session_events(self, session_id: str, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        return (await self.request("GET", f"/v1/sessions/{session_id}/events", params={"after": after, "limit": limit}))["events"]

    async def session_turns(self, session_id: str) -> list[dict[str, Any]]:
        return (await self.request("GET", f"/v1/sessions/{session_id}/turns"))["turns"]

    async def session_tasks(self, session_id: str) -> list[dict[str, Any]]:
        return await self.request("GET", f"/v1/sessions/{session_id}/tasks")

    # tasks
    async def get_task(self, task_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/v1/tasks/{task_id}")

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        return await self.request("POST", f"/v1/tasks/{task_id}/cancel")

    # catalogue
    async def list_providers(self, health: bool = False) -> dict[str, Any]:
        return await self.request("GET", "/v1/providers", params={"health": str(health).lower()})

    async def list_agents(self, project_id: str | None = None) -> list[dict[str, Any]]:
        return await self.request("GET", "/v1/agents", params={"project_id": project_id} if project_id else None)

    async def create_agent(self, project_id: str, name: str, config: dict[str, Any]) -> dict[str, Any]:
        return await self.request("POST", "/v1/agents", json={"project_id": project_id, "name": name, "config": config})

    async def update_agent(self, agent_id: str, *, name: str | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
        body = {k: v for k, v in {"name": name, "config": config}.items() if v is not None}
        return await self.request("PATCH", f"/v1/agents/{agent_id}", json=body)

    # evaluations
    async def start_evaluation(self, project_id: str, agent_id: str, scenarios: list[str] | None = None) -> dict[str, Any]:
        return await self.request("POST", "/v1/evaluations", json={"project_id": project_id, "agent_id": agent_id, "scenarios": scenarios})

    async def get_evaluation(self, evaluation_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/v1/evaluations/{evaluation_id}")

    # realtime
    def connect(self, session: dict[str, Any], *, last_sequence: int | None = None, token: str | None = None) -> RealtimeConnection:
        return RealtimeConnection(session["transport"]["connection_url"], token or session["client_token"], last_sequence)
