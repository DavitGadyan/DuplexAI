"""Local text-to-speech server (Kokoro-82M on ONNX Runtime).

Internal service on the private inference network. Weights are loaded from a
mounted directory; nothing is downloaded at runtime.

``POST /v1/synthesize`` takes one sentence and streams raw PCM16 mono audio at
24 kHz as it is produced. Kokoro synthesises a phrase at a time, so audio for a
short sentence arrives in one or a few chunks ("sentence_chunked" in the model
registry). The caller cancels by closing the connection: the server checks for
a disconnect between chunks and stops.
"""

from __future__ import annotations

import asyncio
import os
import resource
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

MODEL_DIR = Path(os.environ.get("TTS_MODEL_DIR", "/models/tts/kokoro-82m-fp32"))
MODEL_FILE = os.environ.get("TTS_MODEL_FILE", "kokoro-v1.0.onnx")
VOICES_FILE = os.environ.get("TTS_VOICES_FILE", "voices-v1.0.bin")
MODEL_ID = os.environ.get("TTS_MODEL_ID", MODEL_DIR.name)
THREADS = int(os.environ.get("TTS_THREADS", "4"))
DEFAULT_VOICE = os.environ.get("TTS_DEFAULT_VOICE", "af_heart")
SAMPLE_RATE = 24000
LANGUAGES = {"en": "en-us", "en-us": "en-us", "en-gb": "en-gb", "es": "es", "fr": "fr-fr", "it": "it", "pt": "pt-br", "hi": "hi", "ja": "ja", "zh": "cmn"}

state: dict = {"kokoro": None, "error": None, "voices": []}
# One synthesis at a time keeps first-audio latency predictable on a small CPU.
synth_slots = asyncio.Semaphore(int(os.environ.get("TTS_CONCURRENCY", "1")))


def load_model():
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    model_path, voices_path = MODEL_DIR / MODEL_FILE, MODEL_DIR / VOICES_FILE
    for path in (model_path, voices_path):
        if not path.exists():
            raise FileNotFoundError(f"{path} not found; run `make setup-models`")
    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_path), sess_options=options, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, str(voices_path))


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        kokoro = await asyncio.to_thread(load_model)
        state["kokoro"] = kokoro
        state["voices"] = sorted(kokoro.get_voices())
        await asyncio.to_thread(kokoro.create, "Ready.", voice=DEFAULT_VOICE, speed=1.0, lang="en-us")  # warm-up
    except Exception as exc:  # noqa: BLE001 - report not-ready rather than crash-loop
        state["error"] = f"{type(exc).__name__}: {exc}"
    yield


app = FastAPI(title="DuplexAI TTS server", lifespan=lifespan)


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str | None = None
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    language: str = "en"
    response_id: str | None = None


def to_pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


@app.get("/health")
async def health() -> JSONResponse:
    ready = state["kokoro"] is not None
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    return JSONResponse(
        {"ready": ready, "model_id": MODEL_ID, "detail": "ok" if ready else (state["error"] or "loading"),
         "streaming_mode": "sentence_chunked", "resource_usage": {"max_rss_mb": round(rss_mb, 1), "threads": THREADS}},
        status_code=200 if ready else 503,
    )


@app.get("/v1/metadata")
async def metadata() -> dict:
    return {
        "model_id": MODEL_ID, "weights_path": str(MODEL_DIR / MODEL_FILE), "runtime": "onnxruntime", "device": "cpu",
        "sample_rate": SAMPLE_RATE, "encoding": "pcm16", "channels": 1, "streaming_mode": "sentence_chunked",
        "supported_features": {"voice_selection": True, "voice_cloning": False, "speed": True},
        "languages": sorted(LANGUAGES),
    }


@app.get("/v1/voices")
async def voices() -> dict:
    return {"default": DEFAULT_VOICE, "voices": state["voices"]}


@app.post("/v1/synthesize")
async def synthesize(body: SynthesizeRequest, request: Request):
    kokoro = state["kokoro"]
    if kokoro is None:
        return JSONResponse({"error": state["error"] or "model not loaded"}, status_code=503)
    voice = body.voice or DEFAULT_VOICE
    if voice not in state["voices"]:
        return JSONResponse({"error": f"unknown voice '{voice}'", "voices": state["voices"][:20]}, status_code=422)
    lang = LANGUAGES.get(body.language.lower(), "en-us")

    async def audio():
        started = time.perf_counter()
        async with synth_slots:
            if await request.is_disconnected():
                return
            first = True
            async for samples, _rate in kokoro.create_stream(body.text, voice=voice, speed=body.speed, lang=lang):
                if await request.is_disconnected():
                    return  # caller cancelled (barge-in): stop synthesising
                if first:
                    first = False
                    app.state.last_first_audio_ms = int((time.perf_counter() - started) * 1000)
                pcm = to_pcm16(samples)
                # 100 ms slices so the consumer can stop mid-sentence promptly.
                step = SAMPLE_RATE * 2 // 10
                for i in range(0, len(pcm), step):
                    yield pcm[i : i + step]

    return StreamingResponse(audio(), media_type="application/octet-stream", headers={"X-Sample-Rate": str(SAMPLE_RATE), "X-Encoding": "pcm16"})
