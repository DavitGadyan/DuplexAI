"""Local speech-to-text server (faster-whisper / CTranslate2).

Internal service on the private inference network. It loads weights from a
mounted directory and never downloads anything (``local_files_only``).

Protocol, ``ws /v1/stream``::

    client  {"type":"start","language":"en","sample_rate":16000,"partials":true}
    client  <binary PCM16 mono frames> ...
    server  {"type":"partial","text":"..."}            zero or more
    client  {"type":"finish"}
    server  {"type":"final","text":"...","language":"en","audio_ms":1234,"latency_ms":210}

Whisper is not a streaming model. Partials are produced by re-decoding the
buffered audio at an interval ("adapter_chunked" in the model registry), and
the final transcript is a full decode of the utterance.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import resource
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

MODEL_DIR = Path(os.environ.get("STT_MODEL_DIR", "/models/stt/faster-whisper-base"))
MODEL_ID = os.environ.get("STT_MODEL_ID", MODEL_DIR.name)
DEVICE = os.environ.get("STT_DEVICE", "cpu")
COMPUTE_TYPE = os.environ.get("STT_COMPUTE_TYPE", "int8")
BEAM_SIZE = int(os.environ.get("STT_BEAM_SIZE", "1"))
PARTIAL_INTERVAL_S = int(os.environ.get("STT_PARTIAL_INTERVAL_MS", "900")) / 1000
CPU_THREADS = int(os.environ.get("STT_CPU_THREADS", "4"))
PARTIAL_WINDOW_S = 12
MAX_UTTERANCE_S = 60
SAMPLE_RATE = 16000

state: dict = {"model": None, "error": None, "loaded_at": None}
decode_lock = asyncio.Lock()


def load_model():
    from faster_whisper import WhisperModel

    if not (MODEL_DIR / "model.bin").exists():
        raise FileNotFoundError(f"weights not found at {MODEL_DIR}; run `make setup-models`")
    return WhisperModel(str(MODEL_DIR), device=DEVICE, compute_type=COMPUTE_TYPE, cpu_threads=CPU_THREADS, local_files_only=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        state["model"] = await asyncio.to_thread(load_model)
        state["loaded_at"] = time.time()
        # Warm-up so the first real utterance does not pay one-time initialisation.
        await asyncio.to_thread(transcribe, np.zeros(SAMPLE_RATE // 2, dtype=np.float32), "en", 1)
    except Exception as exc:  # noqa: BLE001 - stay up and report not-ready instead of crash-looping
        state["error"] = f"{type(exc).__name__}: {exc}"
    yield


app = FastAPI(title="DuplexAI STT server", lifespan=lifespan)


def transcribe(audio: np.ndarray, language: str | None, beam_size: int) -> tuple[str, str]:
    segments, info = state["model"].transcribe(
        audio,
        language=language or None,
        beam_size=beam_size,
        vad_filter=False,
        condition_on_previous_text=False,
        without_timestamps=True,
        temperature=0.0,
    )
    return " ".join(s.text.strip() for s in segments).strip(), info.language


def to_float(pcm: bytes | bytearray) -> np.ndarray:
    return np.frombuffer(bytes(pcm), dtype=np.int16).astype(np.float32) / 32768.0


@app.get("/health")
async def health() -> JSONResponse:
    ready = state["model"] is not None
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    body = {
        "ready": ready, "model_id": MODEL_ID, "device": DEVICE, "compute_type": COMPUTE_TYPE,
        "detail": "ok" if ready else (state["error"] or "loading"), "streaming_mode": "adapter_chunked",
        "resource_usage": {"max_rss_mb": round(rss_mb, 1), "cpu_threads": CPU_THREADS},
    }
    return JSONResponse(body, status_code=200 if ready else 503)


@app.get("/v1/metadata")
async def metadata() -> dict:
    return {
        "model_id": MODEL_ID, "weights_path": str(MODEL_DIR), "runtime": "faster-whisper", "device": DEVICE,
        "compute_type": COMPUTE_TYPE, "beam_size": BEAM_SIZE, "sample_rate": SAMPLE_RATE, "streaming_mode": "adapter_chunked",
        "supported_features": {"partials": True, "language_detection": True, "speaker_labels": False, "word_timestamps": False},
    }


@app.post("/v1/transcribe")
async def transcribe_once(request: Request, language: str = "en") -> JSONResponse:
    """One-shot transcription of a raw PCM16 mono 16 kHz body. Used by benchmarks."""
    if state["model"] is None:
        return JSONResponse({"error": state["error"] or "model not loaded"}, status_code=503)
    pcm = await request.body()
    started = time.perf_counter()
    async with decode_lock:
        text, detected = await asyncio.to_thread(transcribe, to_float(pcm), language, BEAM_SIZE)
    elapsed = time.perf_counter() - started
    audio_s = len(pcm) / 2 / SAMPLE_RATE
    return JSONResponse({"text": text, "language": detected, "audio_ms": int(audio_s * 1000), "latency_ms": int(elapsed * 1000),
                         "rtf": round(elapsed / audio_s, 3) if audio_s else None})


@app.websocket("/v1/stream")
async def stream(ws: WebSocket) -> None:
    await ws.accept()
    if state["model"] is None:
        await ws.send_text(json.dumps({"type": "error", "message": state["error"] or "model not loaded"}))
        await ws.close()
        return
    buffer = bytearray()
    language = "en"
    partials = True
    last_partial_len = 0
    partial_task: asyncio.Task | None = None
    closed = False

    async def partial_loop() -> None:
        nonlocal last_partial_len
        while not closed:
            await asyncio.sleep(PARTIAL_INTERVAL_S)
            # Only when there is at least 300 ms of new audio and no decode is already running.
            if len(buffer) - last_partial_len < SAMPLE_RATE * 2 * 0.3 or decode_lock.locked():
                continue
            snapshot = bytes(buffer[-PARTIAL_WINDOW_S * SAMPLE_RATE * 2 :])
            last_partial_len = len(buffer)
            async with decode_lock:
                text, _ = await asyncio.to_thread(transcribe, to_float(snapshot), language, 1)
            if text and not closed:
                with contextlib.suppress(Exception):
                    await ws.send_text(json.dumps({"type": "partial", "text": text}))

    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                if len(buffer) < MAX_UTTERANCE_S * SAMPLE_RATE * 2:
                    buffer.extend(message["bytes"])
                continue
            msg = json.loads(message["text"])
            if msg.get("type") == "start":
                language = msg.get("language") or "en"
                partials = bool(msg.get("partials", True))
                if partials and partial_task is None:
                    partial_task = asyncio.create_task(partial_loop())
            elif msg.get("type") == "finish":
                if partial_task:
                    partial_task.cancel()
                    partial_task = None
                started = time.perf_counter()
                audio = to_float(buffer)
                async with decode_lock:
                    text, detected = await asyncio.to_thread(transcribe, audio, language, BEAM_SIZE) if len(audio) else ("", language)
                await ws.send_text(
                    json.dumps(
                        {"type": "final", "text": text, "language": detected, "audio_ms": int(len(audio) / SAMPLE_RATE * 1000),
                         "latency_ms": int((time.perf_counter() - started) * 1000)}
                    )
                )
                buffer.clear()
                last_partial_len = 0
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:200]}))
    finally:
        closed = True
        if partial_task:
            partial_task.cancel()
