#!/usr/bin/env python3
"""Synthesise the demo's user lines with the local Kokoro model.

Runs inside the application image (Kokoro and the registry are there):

    scripts/dc.sh gpu-16g run --rm --no-deps -v "$PWD/demo/video:/out" \
        reasoning-agent python scripts/demo_video/make_user_audio.py /out

Writes ``<out>/user/<id>.wav`` (48 kHz mono PCM16, the rate the browser
records at) for every user line, and ``<out>/narr/<id>.wav`` for every
narration line. The script is ``script.yaml`` (short demo) or the file given
as the second argument, e.g. ``tour.yaml`` (product tour).
"""

from __future__ import annotations

import asyncio
import sys
import wave
from pathlib import Path

import numpy as np
import yaml
from duplex_adapters import TTSConfig
from duplex_models import ModelGateway

HERE = Path(__file__).resolve().parent


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    n_out = int(len(x) * dst / src)
    return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x)


def lines(script: dict) -> list[tuple[str, str, str]]:
    """(folder, id, text) for every line to synthesise."""
    out = [("user", t["id"], t["text"]) for t in script.get("turns", [])]
    for step in script.get("steps", []):
        if "speak" in step:
            out.append(("user", step["speak"]["id"], step["speak"]["text"]))
        if "narrate" in step:
            out.append(("narr", step["narrate"]["id"], step["narrate"]["text"]))
    return out


async def main(out_dir: str, script_name: str = "script.yaml") -> int:
    script = yaml.safe_load((HERE / script_name).read_text())
    voices = {"user": script["user_voice"], "narr": script.get("narrator_voice", "bm_george")}
    tts = ModelGateway.load().provider("tts")
    for folder, line_id, text in lines(script):
        out = Path(out_dir) / folder
        out.mkdir(parents=True, exist_ok=True)
        chunks = [c async for c in tts.synthesize(text, TTSConfig(voice=voices[folder]), f"demo-{line_id}")]
        x = np.frombuffer(b"".join(chunks), dtype="<i2").astype(np.float32)
        y = resample(x, 24000, 48000)
        with wave.open(str(out / f"{line_id}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(np.clip(y, -32768, 32767).astype("<i2").tobytes())
        print(f"{folder}/{line_id}: {len(x) / 24000:.2f}s  {text!r}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "demo/video", sys.argv[2] if len(sys.argv) > 2 else "script.yaml")))
