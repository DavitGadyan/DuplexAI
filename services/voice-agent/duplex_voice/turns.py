"""Deterministic turn-taking (spec §8.2, §22.2).

Endpointing, barge-in thresholds and generation bookkeeping are plain code, not
model output. :class:`TurnDetector` turns a stream of VAD probabilities into
speech-start / speech-end decisions. :class:`GenerationTracker` issues the
response and generation IDs used to reject stale audio (spec §8.3).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from duplex_core import ids


class TurnSignal(Enum):
    SPEECH_START = "speech_start"
    SPEECH_END = "speech_end"
    MAX_TURN = "max_turn"


class TurnDetector:
    def __init__(
        self,
        *,
        threshold: float = 0.5,
        min_speech_ms: int = 120,
        barge_in_min_speech_ms: int = 160,
        endpoint_silence_ms: int = 700,
        max_turn_ms: int = 30_000,
        window_ms: int = 32,
    ):
        self.threshold = threshold
        # Hysteresis: once speaking, a slightly lower probability still counts as speech.
        self.release_threshold = max(threshold - 0.15, 0.05)
        self.min_speech_ms = min_speech_ms
        self.barge_in_min_speech_ms = barge_in_min_speech_ms
        self.endpoint_silence_ms = endpoint_silence_ms
        self.max_turn_ms = max_turn_ms
        self.window_ms = window_ms
        self.in_speech = False
        self._run_ms = 0
        self._silence_ms = 0
        self._turn_ms = 0

    @property
    def turn_ms(self) -> int:
        return self._turn_ms

    @property
    def onset_ms(self) -> int:
        """How long ago speech actually began when SPEECH_START fires."""
        return self._run_ms

    def reset(self) -> None:
        self.in_speech = False
        self._run_ms = self._silence_ms = self._turn_ms = 0

    def on_window(self, prob: float, agent_busy: bool = False) -> TurnSignal | None:
        w = self.window_ms
        if not self.in_speech:
            if prob >= self.threshold:
                self._run_ms += w
            else:
                self._run_ms = 0
            # While the agent is talking, require more evidence: a cough or a bit
            # of echo should not cut it off.
            needed = self.barge_in_min_speech_ms if agent_busy else self.min_speech_ms
            if self._run_ms >= needed:
                self.in_speech = True
                self._turn_ms = self._run_ms
                self._silence_ms = 0
                return TurnSignal.SPEECH_START
            return None

        self._turn_ms += w
        if prob >= self.release_threshold:
            self._silence_ms = 0
        else:
            self._silence_ms += w
        if self._silence_ms >= self.endpoint_silence_ms:
            self.in_speech = False
            self._run_ms = 0
            return TurnSignal.SPEECH_END
        if self._turn_ms >= self.max_turn_ms:
            self.in_speech = False
            self._run_ms = 0
            return TurnSignal.MAX_TURN
        return None


@dataclass(frozen=True)
class Generation:
    response_id: str
    generation_id: int


class GenerationTracker:
    """One monotonically increasing generation per session.

    ``begin()`` starts a response. ``invalidate()`` bumps the generation without
    starting one (barge-in, supersession). Anything still holding an older
    :class:`Generation` must stop: ``is_current`` is checked before every audio
    frame is sent, and the client applies the same rule.
    """

    def __init__(self) -> None:
        self._generation_id = 0
        self._current: Generation | None = None

    @property
    def generation_id(self) -> int:
        return self._generation_id

    @property
    def current(self) -> Generation | None:
        return self._current

    def begin(self) -> Generation:
        self._generation_id += 1
        self._current = Generation(response_id=ids.response_id(), generation_id=self._generation_id)
        return self._current

    def invalidate(self) -> int:
        self._generation_id += 1
        self._current = None
        return self._generation_id

    def finish(self, generation: Generation) -> None:
        if self._current == generation:
            self._current = None

    def is_current(self, generation: Generation) -> bool:
        return self._current is not None and self._current.generation_id == generation.generation_id
