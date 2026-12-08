"""Voice activity detection adapters. VAD is independent from STT (spec §22.3):
replace it without touching the agent contract.

* ``SileroOnnxVAD``  primary neural VAD, ONNX Runtime, CPU, in-process.
* ``WebRtcVAD``      lightweight fallback when the Silero model is unavailable.
* ``EnergyVAD``      MOCK. RMS threshold, deterministic, for automated tests.

All streams take PCM16 mono 16 kHz and return one speech probability per
32 ms window (512 samples).
"""

from __future__ import annotations

import struct
from pathlib import Path

from ..base import ProviderUnavailable, VADProvider, VADStream

SAMPLE_RATE = 16000
WINDOW_SAMPLES = 512
WINDOW_BYTES = WINDOW_SAMPLES * 2


class _Windowed(VADStream):
    window_ms = 32

    def __init__(self) -> None:
        self._buf = bytearray()

    def process(self, pcm: bytes) -> list[float]:
        self._buf.extend(pcm)
        out: list[float] = []
        while len(self._buf) >= WINDOW_BYTES:
            window = bytes(self._buf[:WINDOW_BYTES])
            del self._buf[:WINDOW_BYTES]
            out.append(self._score(window))
        return out

    def _score(self, window: bytes) -> float:
        raise NotImplementedError

    def reset(self) -> None:
        self._buf.clear()


# --------------------------------------------------------------------------- Silero


class _SileroStream(_Windowed):
    CONTEXT = 64

    def __init__(self, session, np):
        super().__init__()
        self._session = session
        self._np = np
        self._inputs = {i.name for i in session.get_inputs()}
        self.reset()

    def reset(self) -> None:
        super().reset()
        np = self._np
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, self.CONTEXT), dtype=np.float32)
        # Older exports (v4) keep separate LSTM states.
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def _score(self, window: bytes) -> float:
        np = self._np
        audio = (np.frombuffer(window, dtype=np.int16).astype(np.float32) / 32768.0)[None, :]
        sr = np.array(SAMPLE_RATE, dtype=np.int64)
        if "state" in self._inputs:
            x = np.concatenate([self._context, audio], axis=1)
            out, self._state = self._session.run(None, {"input": x, "state": self._state, "sr": sr})
            self._context = x[:, -self.CONTEXT :]
        else:
            out, self._h, self._c = self._session.run(None, {"input": audio, "sr": sr, "h": self._h, "c": self._c})
        return float(out.reshape(-1)[0])


class SileroOnnxVAD(VADProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0, models_dir: str | None = None):
        super().__init__(record, endpoint, timeout_s)
        path = Path(models_dir or "/models") / record.weights_path / record.settings.get("model_file", "onnx/model.onnx")
        if not path.exists():
            raise ProviderUnavailable("vad", f"Silero VAD model not found at {path}; run `make setup-models`")
        try:
            import numpy as np
            import onnxruntime as ort
        except ImportError as exc:
            raise ProviderUnavailable("vad", f"onnxruntime is not installed in this process: {exc}") from exc
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._np = np
        self._session = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])

    def create_stream(self) -> VADStream:
        return _SileroStream(self._session, self._np)


# --------------------------------------------------------------------------- WebRTC


class _WebRtcStream(_Windowed):
    def __init__(self, vad):
        super().__init__()
        self._vad = vad

    def _score(self, window: bytes) -> float:
        # webrtcvad accepts only 10/20/30 ms frames: score the first 30 ms of the 32 ms window.
        return 1.0 if self._vad.is_speech(window[: 480 * 2], SAMPLE_RATE) else 0.0


class WebRtcVAD(VADProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0, models_dir: str | None = None):
        super().__init__(record, endpoint, timeout_s)
        try:
            import webrtcvad
        except ImportError as exc:
            raise ProviderUnavailable("vad", f"webrtcvad is not installed: {exc}") from exc
        self._webrtcvad = webrtcvad
        self._aggressiveness = int(record.settings.get("aggressiveness", 2))

    def create_stream(self) -> VADStream:
        return _WebRtcStream(self._webrtcvad.Vad(self._aggressiveness))


# --------------------------------------------------------------------------- mock


class _EnergyStream(_Windowed):
    def __init__(self, threshold: float):
        super().__init__()
        self._threshold = threshold

    def _score(self, window: bytes) -> float:
        samples = struct.unpack(f"<{WINDOW_SAMPLES}h", window)
        rms = (sum(s * s for s in samples) / WINDOW_SAMPLES) ** 0.5
        return 1.0 if rms >= self._threshold else 0.0


class EnergyVAD(VADProvider):
    """MOCK. Loud means speech. Deterministic for tests; not for real audio."""

    def __init__(self, record, endpoint=None, timeout_s: float = 60.0, models_dir: str | None = None):
        super().__init__(record, endpoint, timeout_s)
        self._threshold = float(record.settings.get("rms_threshold", 500))

    def create_stream(self) -> VADStream:
        return _EnergyStream(self._threshold)
