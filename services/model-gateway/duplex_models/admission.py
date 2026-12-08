"""Voice-over-background priority (spec §22.5).

Both agents may share one GPU or one small CPU. The foreground voice turn must
not wait behind a long reasoning generation. The Voice Agent raises a flag for
the duration of each foreground generation; the Reasoning Agent checks it before
starting a new model call and yields for a bounded time.

This is admission control at the call boundary, not preemption: a reasoning
generation already in flight keeps running. It is the right trade for a single
node; a multi-GPU deployment replaces it with separate pools.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from duplex_core.kv import KV, VOICE_ACTIVE_KEY


class VoicePriority:
    def __init__(self, kv: KV, *, flag_ttl_s: int = 30, max_wait_s: float = 6.0, poll_s: float = 0.1):
        self._kv = kv
        self._ttl = flag_ttl_s
        self._max_wait = max_wait_s
        self._poll = poll_s

    @contextlib.asynccontextmanager
    async def voice_turn(self) -> AsyncIterator[None]:
        """Held by the Voice Agent while a foreground response is being generated."""
        try:
            await self._kv.incr(VOICE_ACTIVE_KEY, ttl_s=self._ttl)
        except Exception:  # noqa: BLE001 - priority is best-effort; never block speech on Redis
            yield
            return
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                if await self._kv.decr(VOICE_ACTIVE_KEY) <= 0:
                    await self._kv.delete(VOICE_ACTIVE_KEY)

    async def wait_for_background_slot(self) -> float:
        """Called by the Reasoning Agent before a model call. Returns seconds waited."""
        waited = 0.0
        while waited < self._max_wait:
            try:
                active = int(await self._kv.get(VOICE_ACTIVE_KEY) or 0)
            except Exception:  # noqa: BLE001
                return waited
            if active <= 0:
                return waited
            await asyncio.sleep(self._poll)
            waited += self._poll
        return waited
