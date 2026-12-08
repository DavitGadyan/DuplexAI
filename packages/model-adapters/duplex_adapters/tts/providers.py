"""TTS adapters.

``KokoroHttpTTS`` calls the local ``tts-server`` once per sentence and relays
PCM16 chunks as they arrive (``streaming_mode: sentence_chunked``). Cancelling a
response closes the in-flight HTTP stream, which stops synthesis server-side.

``MockTTS`` is a labelled mock that emits a tone.
"""

from __future__ import annotations

import asyncio
import math
import struct
import time
from collections.abc import AsyncIterator

import httpx

from ..base import ProviderError, ProviderUnavailable, TTSConfig, TTSProvider

_CANCEL_MEMORY = 256


class _CancelSet:
    """Remembers recently cancelled response IDs without growing forever."""

    def __init__(self) -> None:
        self._ids: dict[str, None] = {}

    def add(self, response_id: str) -> None:
        self._ids[response_id] = None
        while len(self._ids) > _CANCEL_MEMORY:
            self._ids.pop(next(iter(self._ids)))

    def __contains__(self, response_id: str) -> bool:
        return response_id in self._ids


class KokoroHttpTTS(TTSProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        if not self.endpoint:
            raise ProviderUnavailable("text_to_speech", f"no endpoint configured for {record.model_id}")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=3.0))
        self._cancelled = _CancelSet()

    async def synthesize(self, text: str, config: TTSConfig, response_id: str) -> AsyncIterator[bytes]:
        if response_id in self._cancelled or not text.strip():
            return
        body = {"text": text, "voice": config.voice, "speed": config.speed, "language": config.language, "response_id": response_id}
        try:
            async with self._client.stream("POST", f"{self.endpoint}/v1/synthesize", json=body) as resp:
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode(errors="replace")[:200]
                    raise ProviderError("text_to_speech", f"tts server returned {resp.status_code}: {detail}")
                carry = b""
                async for chunk in resp.aiter_bytes():
                    if response_id in self._cancelled:
                        return  # leaving the context closes the stream; the server sees the disconnect
                    data = carry + chunk
                    usable = len(data) - (len(data) % 2)
                    carry = data[usable:]
                    if usable:
                        yield data[:usable]
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderUnavailable("text_to_speech", f"cannot reach local TTS server: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderError("text_to_speech", "tts timed out", code="provider_timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("text_to_speech", f"tts stream failed: {exc}") from exc

    async def cancel(self, response_id: str) -> None:
        self._cancelled.add(response_id)

    async def health(self):
        started = time.perf_counter()
        try:
            resp = await self._client.get(f"{self.endpoint}/health", timeout=3.0)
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

    async def close(self) -> None:
        await self._client.aclose()


class MockTTS(TTSProvider):
    """MOCK. A 220 Hz tone, 55 ms per character, generated faster than real time.
    Not speech. Lets tests measure durations, cancellation and stale-chunk handling."""

    ms_per_char = 55
    chunk_ms = 40
    chunk_delay_s = 0.002

    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        self._cancelled = _CancelSet()
        self.fail_next = False

    async def synthesize(self, text: str, config: TTSConfig, response_id: str) -> AsyncIterator[bytes]:
        if self.fail_next:
            self.fail_next = False
            raise ProviderUnavailable("text_to_speech", "mock TTS outage")
        total_ms = max(len(text.strip()) * self.ms_per_char, self.chunk_ms)
        samples_per_chunk = config.sample_rate * self.chunk_ms // 1000
        step = 2 * math.pi * 220 / config.sample_rate
        phase = 0
        for _ in range(total_ms // self.chunk_ms):
            if response_id in self._cancelled:
                return
            frame = struct.pack(
                f"<{samples_per_chunk}h", *(int(6000 * math.sin(step * (phase + i))) for i in range(samples_per_chunk))
            )
            phase += samples_per_chunk
            await asyncio.sleep(self.chunk_delay_s)
            yield frame

    async def cancel(self, response_id: str) -> None:
        self._cancelled.add(response_id)
