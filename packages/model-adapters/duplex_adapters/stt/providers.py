"""STT adapters.

``WhisperWsSTT`` talks to the local ``stt-server`` (faster-whisper) over a
private WebSocket. Partials come from re-decoding a growing buffer
(``streaming_mode: adapter_chunked``), not from native token streaming.

``MockSTT`` is a labelled mock that emits scripted text.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque

import httpx

from ..base import (
    FinalTranscript,
    ProviderError,
    ProviderUnavailable,
    STTCallbacks,
    STTProvider,
    STTStream,
    STTStreamConfig,
)


class _WhisperStream(STTStream):
    def __init__(self, ws, callbacks: STTCallbacks, timeout_s: float):
        self._ws = ws
        self._callbacks = callbacks
        self._timeout_s = timeout_s
        self._final: asyncio.Future[FinalTranscript] = asyncio.get_running_loop().create_future()
        self._reader = asyncio.create_task(self._read())
        self._closed = False

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    continue
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "partial" and self._callbacks.on_partial:
                    await self._callbacks.on_partial(msg.get("text", ""))
                elif kind == "final" and not self._final.done():
                    self._final.set_result(
                        FinalTranscript(
                            text=msg.get("text", "").strip(),
                            language=msg.get("language", "en"),
                            audio_ms=int(msg.get("audio_ms", 0)),
                            latency_ms=int(msg.get("latency_ms", 0)),
                        )
                    )
                elif kind == "error" and not self._final.done():
                    self._final.set_exception(ProviderError("speech_to_text", msg.get("message", "stt error")))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - connection dropped mid-turn
            if not self._final.done():
                self._final.set_exception(ProviderUnavailable("speech_to_text", f"stt stream closed: {exc}"))
        else:
            if not self._final.done():
                self._final.set_exception(ProviderUnavailable("speech_to_text", "stt stream closed before final"))

    async def send_audio(self, pcm: bytes) -> None:
        if self._closed:
            return
        try:
            await self._ws.send(pcm)
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable("speech_to_text", f"stt stream send failed: {exc}") from exc

    async def finish_turn(self) -> FinalTranscript:
        try:
            await self._ws.send(json.dumps({"type": "finish"}))
            return await asyncio.wait_for(asyncio.shield(self._final), self._timeout_s)
        except TimeoutError as exc:
            raise ProviderError("speech_to_text", "final transcript timed out", code="provider_timeout") from exc
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable("speech_to_text", f"stt finish failed: {exc}") from exc

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._reader
        with contextlib.suppress(Exception):
            await self._ws.close()
        if not self._final.done():
            self._final.cancel()


class WhisperWsSTT(STTProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        if not self.endpoint:
            raise ProviderUnavailable("speech_to_text", f"no endpoint configured for {record.model_id}")
        self._ws_url = self.endpoint.replace("http://", "ws://").replace("https://", "wss://") + "/v1/stream"

    async def start_stream(self, config: STTStreamConfig, callbacks: STTCallbacks) -> STTStream:
        import websockets

        try:
            ws = await websockets.connect(self._ws_url, open_timeout=3, max_size=2**20, ping_interval=20)
            await ws.send(
                json.dumps(
                    {
                        "type": "start",
                        "language": config.language,
                        "sample_rate": config.sample_rate,
                        "partials": callbacks.on_partial is not None,
                    }
                )
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable("speech_to_text", f"cannot reach local STT server: {exc}") from exc
        return _WhisperStream(ws, callbacks, self.timeout_s)

    async def health(self):
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.endpoint}/health")
                body = resp.json() if resp.status_code == 200 else {}
            return self._health(
                resp.status_code == 200 and body.get("ready", False),
                body.get("detail", f"status {resp.status_code}"),
                latency_ms=int((time.perf_counter() - started) * 1000),
                loaded_revision=body.get("model_id"),
                resource_usage=body.get("resource_usage", {}),
            )
        except Exception as exc:  # noqa: BLE001
            return self._health(False, f"unreachable: {type(exc).__name__}")


# --------------------------------------------------------------------------- mock


class _MockStream(STTStream):
    def __init__(self, provider: MockSTT, callbacks: STTCallbacks):
        self._provider = provider
        self._callbacks = callbacks
        self._bytes = 0
        self._partial_sent = False

    async def send_audio(self, pcm: bytes) -> None:
        self._bytes += len(pcm)
        # One partial after ~300 ms of audio, to exercise the partial path.
        if not self._partial_sent and self._bytes >= 16000 * 2 * 0.3 and self._callbacks.on_partial:
            self._partial_sent = True
            text = self._provider.peek()
            await self._callbacks.on_partial(" ".join(text.split()[:2]))

    async def finish_turn(self) -> FinalTranscript:
        if self._provider.fail_next:
            self._provider.fail_next = False
            raise ProviderUnavailable("speech_to_text", "mock STT outage")
        await asyncio.sleep(self._provider.latency_s)
        return FinalTranscript(
            text=self._provider.pop(), language="en", audio_ms=int(self._bytes / 32), latency_ms=int(self._provider.latency_s * 1000)
        )

    async def close(self) -> None:
        return None


class MockSTT(STTProvider):
    """MOCK. Returns queued scripts in order; does not recognise speech.

    Tests queue what the next utterances should "be heard" as with :meth:`script`.
    With an empty queue it returns a fixed phrase.
    """

    default_text = "hello"
    latency_s = 0.02

    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        self._queue: deque[str] = deque()
        self.fail_next = False

    def script(self, *utterances: str) -> None:
        self._queue.extend(utterances)

    def peek(self) -> str:
        return self._queue[0] if self._queue else self.default_text

    def pop(self) -> str:
        return self._queue.popleft() if self._queue else self.default_text

    async def start_stream(self, config: STTStreamConfig, callbacks: STTCallbacks) -> STTStream:
        return _MockStream(self, callbacks)
