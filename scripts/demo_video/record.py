#!/usr/bin/env python3
"""Record a scripted voice session in the real web app.

    uv run --with playwright python scripts/demo_video/record.py \
        --url http://127.0.0.1:3100 --out demo/video

What it does
------------
* Opens the web app in headless Chromium at 1920x1080 and records the screen.
* Replaces ``navigator.mediaDevices.getUserMedia`` with a synthetic stream.
  ``window.__demoSpeak(url)`` plays a pre-synthesised user line into that
  stream, so the app's own capture worklet, the VAD, STT and the agents all
  run exactly as with a physical microphone.
* Taps every node that connects to an ``AudioContext.destination`` (the agent's
  playback worklet) into a ``MediaRecorder`` to capture what the user hears.
* Logs every JSON WebSocket frame with a wall-clock timestamp. The composer
  uses that log for subtitles and latency badges.

Outputs in ``<out>/raw``: ``screen.mp4``, ``agent-<n>.webm``,
``events.jsonl`` and ``timeline.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent

INIT_JS = r"""
(() => {
  const NativeAC = window.AudioContext;
  const state = { recorders: [], clips: [], lastAgentSound: 0 };
  window.__demoState = state;

  let micCtx = null, micDest = null;
  function mic() {
    if (!micCtx) {
      micCtx = new NativeAC({ sampleRate: 48000 });
      micDest = micCtx.createMediaStreamDestination();
    }
    return micCtx;
  }
  const md = navigator.mediaDevices || (navigator.mediaDevices = {});
  md.getUserMedia = async () => { mic(); await micCtx.resume(); return micDest.stream; };
  md.enumerateDevices = async () => [{ kind: "audioinput", deviceId: "demo", label: "Demo microphone", groupId: "demo" }];

  window.__demoSpeak = async (url) => {
    mic(); await micCtx.resume();
    const data = await (await fetch(url)).arrayBuffer();
    const buffer = await micCtx.decodeAudioData(data);
    const src = micCtx.createBufferSource();
    src.buffer = buffer;
    src.connect(micDest);
    const startedAt = Date.now();
    src.start();
    state.clips.push({ url, startedAt, duration: buffer.duration });
    await new Promise((resolve) => { src.onended = resolve; });
    return { startedAt, endedAt: Date.now(), duration: buffer.duration };
  };

  // Tap agent playback: anything connected to a destination that is not our mic.
  const origConnect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (target, ...rest) {
    const result = origConnect.call(this, target, ...rest);
    try {
      if (target instanceof AudioDestinationNode && this.context !== micCtx) {
        const tap = this.context.createMediaStreamDestination();
        origConnect.call(this, tap);
        // Level meter on the agent's real output: lets the driver wait for true silence.
        const analyser = this.context.createAnalyser();
        analyser.fftSize = 2048;
        origConnect.call(this, analyser);
        const buf = new Float32Array(analyser.fftSize);
        setInterval(() => {
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
          if (Math.sqrt(sum / buf.length) > 0.004) state.lastAgentSound = Date.now();
        }, 30);
        const rec = new MediaRecorder(tap.stream, { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 128000 });
        const entry = { chunks: [], startedAt: null, sampleRate: this.context.sampleRate };
        rec.ondataavailable = (e) => { if (e.data && e.data.size) entry.chunks.push(e.data); };
        rec.onstart = () => { entry.startedAt = Date.now(); };
        entry.rec = rec;
        rec.start(500);
        state.recorders.push(entry);
      }
    } catch (err) { console.warn("demo tap failed", err); }
    return result;
  };

  window.__demoCollect = async () => {
    const out = [];
    for (const entry of state.recorders) {
      if (entry.rec.state !== "inactive") {
        await new Promise((resolve) => { entry.rec.onstop = resolve; entry.rec.stop(); });
      }
      const blob = new Blob(entry.chunks, { type: "audio/webm" });
      const b64 = await new Promise((resolve) => {
        const r = new FileReader();
        r.onload = () => resolve(String(r.result).split(",")[1] || "");
        r.readAsDataURL(blob);
      });
      out.push({ startedAt: entry.startedAt, sampleRate: entry.sampleRate, b64 });
    }
    return { recorders: out, clips: state.clips };
  };
  window.__demoQuietMs = () => Date.now() - state.lastAgentSound;
})();
"""


class EventLog:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.cond = asyncio.Condition()

    def attach(self, page) -> None:
        def on_ws(ws) -> None:
            def on_frame(payload, direction: str = "in") -> None:
                if isinstance(payload, (bytes, bytearray)):
                    return
                try:
                    data = json.loads(payload)
                except ValueError:
                    return
                if not isinstance(data, dict) or "type" not in data:
                    return
                self.events.append({"t": time.time(), "dir": direction, "event": data})
                asyncio.get_event_loop().create_task(self._notify())

            ws.on("framereceived", on_frame)
            ws.on("framesent", lambda payload: on_frame(payload, "out"))

        page.on("websocket", on_ws)

    async def _notify(self) -> None:
        async with self.cond:
            self.cond.notify_all()

    async def wait_for(self, predicate, after: float, timeout: float) -> dict:
        deadline = time.time() + timeout

        def find():
            for e in self.events:
                if e["t"] >= after and e.get("dir", "in") == "in" and predicate(e["event"]):
                    return e
            return None

        async with self.cond:
            while True:
                hit = find()
                if hit:
                    return hit
                left = deadline - time.time()
                if left <= 0:
                    raise TimeoutError("timed out waiting for event")
                try:
                    await asyncio.wait_for(self.cond.wait(), timeout=min(left, 1.0))
                except TimeoutError:
                    pass


async def _wait_out(self, predicate, after: float, timeout: float):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for e in self.events:
            if e["t"] >= after and e.get("dir") == "out" and predicate(e["event"]):
                return e
        await asyncio.sleep(0.1)
    return None


EventLog.wait_for_out = _wait_out


def is_type(*types):
    return lambda ev: ev.get("type") in types


async def run(args) -> int:
    script = yaml.safe_load((HERE / "script.yaml").read_text())
    out = Path(args.out)
    raw = out / "raw"
    if raw.exists():
        shutil.rmtree(raw)
    raw.mkdir(parents=True)
    user_dir = (out / "user").resolve()
    for turn in script["turns"]:
        if not (user_dir / f"{turn['id']}.wav").exists():
            print(f"missing {user_dir}/{turn['id']}.wav: run make_user_audio.py first", file=sys.stderr)
            return 2

    log = EventLog()
    timeline: dict = {"turns": []}
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--autoplay-policy=no-user-gesture-required", "--mute-audio", "--use-fake-ui-for-media-stream"],
        )
        context = await browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=1,
        )
        await context.add_init_script(INIT_JS)
        # Serve the user clips from the same origin as the app, so fetch() works without CORS.
        async def serve_clip(route):
            name = route.request.url.rsplit("/", 1)[-1]
            await route.fulfill(path=str(user_dir / name), content_type="audio/wav")

        await context.route("**/__demo_audio/*.wav", serve_clip)
        page = await context.new_page()
        log.attach(page)
        # Screen capture through the DevTools screencast: every frame carries its own
        # wall-clock timestamp, so the video lines up exactly with the event log.
        frames_dir = raw / "frames"
        frames_dir.mkdir()
        frames: list[tuple[float, Path]] = []
        cdp = await context.new_cdp_session(page)

        async def on_frame(params) -> None:
            path = frames_dir / f"{len(frames):06d}.jpg"
            path.write_bytes(base64.b64decode(params["data"]))
            frames.append((params["metadata"].get("timestamp") or time.time(), path))
            try:
                await cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
            except Exception:  # noqa: BLE001 - session may be closing
                pass

        cdp.on("Page.screencastFrame", lambda params: asyncio.ensure_future(on_frame(params)))
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "maxWidth": 1920, "maxHeight": 1080, "everyNthFrame": 1})
        timeline["video_t0"] = time.time()
        await page.goto(args.url.rstrip("/") + script.get("page", "/"), wait_until="networkidle")
        await page.wait_for_timeout(1500)
        timeline["page_ready"] = time.time()

        await page.get_by_role("button", name="Start session").click()
        await page.get_by_text("Live", exact=True).first.wait_for(timeout=60000)
        await page.wait_for_timeout(800)
        await page.get_by_role("button", name="Turn microphone on").click()
        await log.wait_for(is_type("audio.input.started"), after=timeline["video_t0"], timeout=20)
        timeline["mic_on"] = time.time()
        await page.wait_for_timeout(1500)

        for turn in script["turns"]:
            print(f"> {turn['id']}: {turn['text']}")
            spoken = await page.evaluate("(u) => window.__demoSpeak(u)", f"/__demo_audio/{turn['id']}.wav")
            started, ended = spoken["startedAt"] / 1000, spoken["endedAt"] / 1000
            entry = {"id": turn["id"], "text": turn["text"], "speak_start": started, "speak_end": ended}
            final = await log.wait_for(is_type("transcript.final"), after=started, timeout=30)
            entry["transcript"] = final["event"]["payload"].get("text")
            print(f"  heard: {entry['transcript']!r}")
            if turn.get("wait_for") == "task":
                done = await log.wait_for(is_type("task.completed", "task.failed"), after=started, timeout=script["timeout_s"])
                entry["task_end"] = done["t"]
                entry["task_status"] = done["event"]["type"]
                print(f"  task: {done['event']['type']} after {done['t'] - ended:.1f}s")
                resp = await log.wait_for(is_type("agent.response.completed"), after=done["t"], timeout=script["timeout_s"])
            else:
                resp = await log.wait_for(is_type("agent.response.completed"), after=started, timeout=script["timeout_s"])
            entry["response_end"] = resp["t"]
            # The server can finish a response before the browser has played all of it,
            # and the client's playback "ended" report fires on any buffer underrun.
            # So wait for 1.5 s of real silence on the agent's audio output.
            deadline = time.time() + 90
            while time.time() < deadline and await page.evaluate("() => window.__demoQuietMs()") < 1500:
                await page.wait_for_timeout(100)
            entry["playback_end"] = time.time() - 1.5
            print(f"  reply: {resp['event']['payload'].get('text', '')[:140]!r}")
            timeline["turns"].append(entry)
            await page.wait_for_timeout(int(turn.get("pause_after_s", 1.0) * 1000))

        timeline["end"] = time.time()
        collected = await page.evaluate("() => window.__demoCollect()")
        await page.wait_for_timeout(500)
        await cdp.send("Page.stopScreencast")
        await context.close()
        await browser.close()

    # Frames arrive only when the screen changes: hold each one until the next.
    frames.sort()
    lines = []
    times = [timeline["video_t0"]] + [t for t, _ in frames[1:]] + [timeline["end"]]
    for i, (_, path) in enumerate(frames):
        dur = max(times[i + 1] - times[i], 0.001)
        lines.append(f"file '{path.resolve()}'\nduration {dur:.4f}")
    lines.append(f"file '{frames[-1][1].resolve()}'")
    (raw / "frames.txt").write_text("\n".join(lines) + "\n")
    # The browser is closed by now, so blocking here is fine.
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(raw / "frames.txt"),  # noqa: ASYNC221
                    "-vf", "fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "14", str(raw / "screen.mp4")], check=True)
    shutil.rmtree(frames_dir, ignore_errors=True)

    timeline["agent_audio"] = []
    for i, rec in enumerate(collected["recorders"]):
        path = raw / f"agent-{i}.webm"
        path.write_bytes(base64.b64decode(rec["b64"]))
        timeline["agent_audio"].append({"file": path.name, "started_at": (rec["startedAt"] or 0) / 1000})
    timeline["user_clips"] = [
        {"file": str(user_dir / Path(c["url"]).name), "started_at": c["startedAt"] / 1000, "duration": c["duration"]}
        for c in collected["clips"]
    ]
    (raw / "timeline.json").write_text(json.dumps(timeline, indent=2))
    with (raw / "events.jsonl").open("w") as f:
        for e in log.events:
            f.write(json.dumps(e) + "\n")
    print(f"recorded {timeline['end'] - timeline['video_t0']:.1f}s -> {raw}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:3100")
    ap.add_argument("--out", default="demo/video")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
