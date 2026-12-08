#!/usr/bin/env python3
"""Record the narrated product tour described in tour.yaml.

    uv run --no-project --with playwright --with pyyaml \
        python scripts/demo_video/tour.py --url http://127.0.0.1:3100 --out demo/tour

Same capture as record.py (synthetic microphone into the app's real capture
path, agent audio tapped in the page, every WebSocket frame logged, DevTools
screencast), driven by a list of steps instead of a fixed conversation.
Narration is never played into the microphone: the recorder only notes when
each narration line starts, and compose_video.py mixes it into the soundtrack.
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
import wave
from pathlib import Path

import yaml
from playwright.async_api import async_playwright
from record import INIT_JS, EventLog, is_type

HERE = Path(__file__).resolve().parent


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


async def wait_quiet(page, ms: int = 1500, timeout_s: float = 90) -> None:
    """Until the agent's audio output has been silent for `ms`."""
    deadline = time.time() + timeout_s
    while time.time() < deadline and await page.evaluate("() => window.__demoQuietMs()") < ms:
        await page.wait_for_timeout(100)


async def run(args) -> int:
    script = yaml.safe_load((HERE / args.script).read_text())
    out = Path(args.out)
    raw = out / "raw"
    if raw.exists():
        shutil.rmtree(raw)
    raw.mkdir(parents=True)
    user_dir, narr_dir = (out / "user").resolve(), (out / "narr").resolve()
    timeout = script.get("timeout_s", 150)

    log = EventLog()
    timeline: dict = {"turns": [], "narration": [], "steps": []}
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True, args=["--autoplay-policy=no-user-gesture-required", "--mute-audio", "--use-fake-ui-for-media-stream"])
        context = await browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        await context.add_init_script(INIT_JS)

        async def serve_clip(route):
            await route.fulfill(path=str(user_dir / route.request.url.rsplit("/", 1)[-1]), content_type="audio/wav")

        await context.route("**/__demo_audio/*.wav", serve_clip)
        page = await context.new_page()
        log.attach(page)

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
        await page.goto(args.url.rstrip("/") + script.get("start_page", "/"), wait_until="networkidle")
        await page.wait_for_timeout(1200)
        timeline["page_ready"] = time.time()
        last_speak = timeline["video_t0"]

        for step in script["steps"]:
            kind, spec = next(iter(step.items()))
            if not isinstance(spec, dict):  # "pause: 1.0"
                spec = {"s": spec}
            t_step = time.time()
            print(f"> {kind} {spec.get('id') or spec.get('name') or spec.get('to') or spec.get('s') or ''}")

            if kind == "narrate":
                # Never talk over the agent: start only after 1.5 s of real silence.
                await wait_quiet(page)
                clip = narr_dir / f"{spec['id']}.wav"
                dur = wav_seconds(clip)
                timeline["narration"].append({"file": str(clip), "started_at": time.time(), "duration": dur, "text": spec["text"]})
                await page.wait_for_timeout(int((dur + 0.35) * 1000))

            elif kind == "scroll":
                await page.evaluate("(y) => window.scrollTo({ top: y, behavior: 'smooth' })", spec.get("to", 0))
                await page.wait_for_timeout(900)

            elif kind == "pause":
                await page.wait_for_timeout(int(float(spec.get("s", 1)) * 1000))

            elif kind == "start_session":
                await page.get_by_role("button", name="Start session").first.click()
                await page.get_by_text("Live", exact=True).first.wait_for(timeout=60000)
                await page.wait_for_timeout(700)
                await page.get_by_role("button", name="Turn microphone on").first.click()
                await log.wait_for(is_type("audio.input.started"), after=t_step, timeout=20)
                await page.wait_for_timeout(1200)

            elif kind == "nav":
                await page.get_by_role("link", name=spec["name"], exact=True).first.click()
                await page.wait_for_load_state("networkidle")
                await page.wait_for_timeout(900)

            elif kind == "speak":
                spoken = await page.evaluate("(u) => window.__demoSpeak(u)", f"/__demo_audio/{spec['id']}.wav")
                started, ended = spoken["startedAt"] / 1000, spoken["endedAt"] / 1000
                last_speak = started
                entry = {"id": spec["id"], "text": spec["text"], "speak_start": started, "speak_end": ended}
                try:
                    final = await log.wait_for(is_type("transcript.final"), after=started, timeout=30)
                    entry["transcript"] = final["event"]["payload"].get("text")
                except TimeoutError:
                    entry["transcript"] = None
                print(f"  heard: {entry['transcript']!r}")
                wait_for = spec.get("wait_for", "response")
                if wait_for == "confirmation":
                    try:
                        await page.get_by_role("dialog").first.wait_for(timeout=timeout * 1000)
                        entry["confirmation_shown"] = time.time()
                        # The agent also *says* that it needs approval, a moment after the dialog opens.
                        try:
                            await log.wait_for(is_type("agent.response.completed"), after=entry["confirmation_shown"] - 1.0, timeout=20)
                        except TimeoutError:
                            pass
                        await wait_quiet(page)
                    except Exception as exc:  # noqa: BLE001
                        print(f"  no confirmation dialog: {exc}")
                elif wait_for in ("response", "ack"):
                    resp = await log.wait_for(is_type("agent.response.completed"), after=started, timeout=timeout)
                    print(f"  reply: {resp['event']['payload'].get('text', '')[:120]!r}")
                    await wait_quiet(page)
                timeline["turns"].append(entry)

            elif kind == "approve":
                dialog = page.get_by_role("dialog").first
                if await dialog.count():
                    await page.wait_for_timeout(600)
                    await dialog.locator(".btn-primary").first.click()
                    print("  approved")
                else:
                    print("  no dialog to approve")

            elif kind == "wait_quiet":
                await page.wait_for_timeout(1500)
                await wait_quiet(page)

            elif kind == "wait_task":
                done = await log.wait_for(is_type("task.completed", "task.failed"), after=last_speak, timeout=timeout)
                print(f"  task: {done['event']['type']} after {done['t'] - last_speak:.1f}s")
                if timeline["turns"]:
                    timeline["turns"][-1]["task_end"] = done["t"]
                try:
                    await log.wait_for(is_type("agent.response.completed"), after=done["t"], timeout=timeout)
                except TimeoutError:
                    pass
                await wait_quiet(page)

            elif kind == "end_session":
                await page.get_by_role("button", name="End session").first.click()
                await page.wait_for_timeout(1000)

            timeline["steps"].append({"kind": kind, "t": t_step, "spec": spec})

        timeline["end"] = time.time()
        collected = await page.evaluate("() => window.__demoCollect()")
        await page.wait_for_timeout(400)
        await cdp.send("Page.stopScreencast")
        await context.close()
        await browser.close()

    frames.sort()
    times = [timeline["video_t0"]] + [t for t, _ in frames[1:]] + [timeline["end"]]
    concat = []
    for i, (_, path) in enumerate(frames):
        concat.append(f"file '{path.resolve()}'\nduration {max(times[i + 1] - times[i], 0.001):.4f}")
    concat.append(f"file '{frames[-1][1].resolve()}'")
    (raw / "frames.txt").write_text("\n".join(concat) + "\n")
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
    (raw / "timeline.json").write_text(json.dumps(timeline, indent=2, default=str))
    with (raw / "events.jsonl").open("w") as f:
        for e in log.events:
            f.write(json.dumps(e) + "\n")
    print(f"recorded {timeline['end'] - timeline['video_t0']:.1f}s -> {raw}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:3100")
    ap.add_argument("--out", default="demo/tour")
    ap.add_argument("--script", default="tour.yaml")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
