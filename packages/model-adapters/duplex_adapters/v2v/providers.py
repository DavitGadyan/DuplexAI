"""Native speech-to-speech adapters (spec §4.2).

Only a MOCK exists in this build. It is disabled in the registry by default and
exists to exercise mode switching, capability checks and cascaded fallback. A
real local adapter (for example Kyutai Moshi) implements the same
:class:`V2VProvider` interface.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import struct

from ..base import V2VCallbacks, V2VProvider, V2VSession, V2VSessionConfig


class _MockV2VSession(V2VSession):
    REPLY = "This is the mock speech to speech provider."

    def __init__(self, config: V2VSessionConfig, callbacks: V2VCallbacks):
        self._config = config
        self._callbacks = callbacks
        self._bytes = 0
        self._silence = 0
        self._speaking: asyncio.Task | None = None
        self._closed = False

    async def send_audio(self, pcm: bytes) -> None:
        if self._closed:
            return
        samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) - len(pcm) % 2])
        loud = bool(samples) and (sum(s * s for s in samples) / len(samples)) ** 0.5 >= 500
        if loud:
            self._bytes += len(pcm)
            self._silence = 0
            if self._speaking and not self._speaking.done():
                await self.interrupt()
        elif self._bytes:
            self._silence += len(pcm)
            # 500 ms of quiet after speech ends the "user turn".
            if self._silence >= 16000 and not (self._speaking and not self._speaking.done()):
                self._bytes = 0
                self._speaking = asyncio.create_task(self._reply())

    async def _reply(self) -> None:
        rate = self._config.output_sample_rate
        per_chunk = rate * 40 // 1000
        step = 2 * math.pi * 330 / rate
        if self._callbacks.on_output_transcript:
            await self._callbacks.on_output_transcript(self.REPLY, True)
        for n in range(25):
            frame = struct.pack(f"<{per_chunk}h", *(int(5000 * math.sin(step * (n * per_chunk + i))) for i in range(per_chunk)))
            await self._callbacks.on_audio(frame)
            await asyncio.sleep(0.002)
        if self._callbacks.on_response_done:
            await self._callbacks.on_response_done()

    async def interrupt(self) -> None:
        if self._speaking and not self._speaking.done():
            self._speaking.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._speaking

    async def close(self) -> None:
        self._closed = True
        await self.interrupt()


class MockV2V(V2VProvider):
    """MOCK. Replies to any utterance with a tone and a fixed transcript. It does not
    transcribe input (``input_transcription`` is false) and cannot call tools."""

    async def open_session(self, config: V2VSessionConfig, callbacks: V2VCallbacks) -> V2VSession:
        return _MockV2VSession(config, callbacks)
