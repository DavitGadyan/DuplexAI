#!/usr/bin/env python3
"""Turn a recording from record.py into the finished demo video.

    uv run --with playwright python scripts/demo_video/compose_video.py \
        --out demo/video --metrics demo/video/metrics.json

* Mixes the user's lines and the agent's recorded voice onto one track, using
  the wall-clock times that record.py logged.
* Speeds up long stretches where nobody speaks (for example while the
  reasoning agent works) and labels them on screen with the speed factor.
* Burns in subtitles ("You" and "Duplex") from the session's own events,
  latency badges from ``agent.response.completed.metrics`` and a task badge.
* Adds a title card and an end card with the measured numbers from
  ``metrics.json``. Nothing on the cards is typed in by hand except the text in
  that file, which must come from the benchmark, e2e and evaluate outputs.

Writes ``<out>/duplexai-demo.mp4`` and ``<out>/duplexai-demo.srt``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

RATE = 48000
TITLE_S = 3.5
END_S = 6.0
FPS = 30
SPEED_MIN_GAP_S = 6.0  # silent gaps longer than this are sped up
SPEED_FACTOR = 4.0
KEEP_EDGE_S = 1.2  # keep this much real-time silence on each side of a gap


# ----------------------------------------------------------------- audio

def decode(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        check=True, capture_output=True,
    ).stdout
    return np.frombuffer(raw, dtype="<i2").astype(np.float32)


def audible_intervals(x: np.ndarray, at: float, merge_gap: float = 0.7) -> list[tuple[float, float]]:
    """Where a track is audible, in seconds on the recording timeline."""
    frame = RATE // 50
    spans: list[list[float]] = []
    for i in range(0, len(x) - frame, frame):
        if np.sqrt(np.mean(x[i:i + frame] ** 2) + 1e-9) > 300:
            t = at + i / RATE
            if spans and t - spans[-1][1] <= merge_gap:
                spans[-1][1] = t + 0.02
            else:
                spans.append([t, t + 0.02])
    return [(a, b) for a, b in spans]


def build_mix(timeline: dict, raw: Path, t0: float, t1: float):
    """Mixed track, a per-sample 'someone is audible' mask on [t0, t1], and the agent's audible spans."""
    n = int((t1 - t0) * RATE) + 1
    mix = np.zeros(n, dtype=np.float32)
    voiced = np.zeros(n, dtype=bool)

    def place(x: np.ndarray, at: float, gain: float) -> None:
        start = int((at - t0) * RATE)
        if start < 0:
            x, start = x[-start:], 0
        end = min(n, start + len(x))
        if end <= start:
            return
        seg = x[: end - start] * gain
        mix[start:end] += seg
        # 20 ms frames above a small threshold count as audible
        frame = RATE // 50
        for i in range(0, end - start, frame):
            if np.sqrt(np.mean(seg[i:i + frame] ** 2) + 1e-9) > 300:
                voiced[start + i:start + i + frame] = True

    for clip in timeline["user_clips"]:
        with wave.open(clip["file"]) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
        place(x, clip["started_at"], 0.9)
    # Narration is shown as a caption only (no narrator voice), but its time is never sped up,
    # so the caption stays on screen long enough to read.
    for clip in timeline.get("narration", []):
        a = max(0, int((clip["started_at"] - t0) * RATE))
        b = min(n, int((clip["started_at"] + clip["duration"] + 0.3 - t0) * RATE))
        voiced[a:b] = True
    agent_spans: list[tuple[float, float]] = []
    for rec in timeline["agent_audio"]:
        if rec["started_at"]:
            x = decode(raw / rec["file"])
            place(x, rec["started_at"], 1.0)
            agent_spans += audible_intervals(x, rec["started_at"])
    peak = np.max(np.abs(mix)) or 1.0
    if peak > 30000:
        mix *= 30000 / peak
    return mix, voiced, sorted(agent_spans)


def plan_segments(voiced: np.ndarray, duration: float) -> list[tuple[float, float, float]]:
    """(start, end, speed) on the recording timeline."""
    frame = RATE // 50
    active = [voiced[i:i + frame].any() for i in range(0, len(voiced), frame)]
    segments: list[tuple[float, float, float]] = []
    cursor = 0.0
    i = 0
    while i < len(active):
        if active[i]:
            i += 1
            continue
        j = i
        while j < len(active) and not active[j]:
            j += 1
        a, b = i * 0.02, min(j * 0.02, duration)
        if b - a >= SPEED_MIN_GAP_S and a > 0.5:
            fa, fb = a + KEEP_EDGE_S, b - KEEP_EDGE_S
            if fa > cursor:
                segments.append((cursor, fa, 1.0))
            segments.append((fa, fb, SPEED_FACTOR))
            cursor = fb
        i = j
    if cursor < duration:
        segments.append((cursor, duration, 1.0))
    return segments


def mapper(segments):
    def m(t: float) -> float:
        out = 0.0
        for a, b, s in segments:
            if t <= a:
                break
            out += (min(t, b) - a) / s
        return out
    return m


def apply_segments_audio(mix: np.ndarray, segments) -> np.ndarray:
    parts = []
    for a, b, s in segments:
        seg = mix[int(a * RATE):int(b * RATE)]
        if s == 1.0:
            parts.append(seg)
        else:  # silent gap: just shorten it
            parts.append(np.zeros(int(len(seg) / s), dtype=np.float32))
    return np.concatenate(parts) if parts else mix


# ----------------------------------------------------------------- subtitles

def ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def srt_time(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def chunk_text(text: str, limit: int = 84) -> list[str]:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    out: list[str] = []
    for s in sentences:
        words, cur = s.split(), ""
        for w in words:
            if len(cur) + len(w) + 1 > limit and cur:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            out.append(cur)
    # fold very short pieces ("Hi!") into the next line so nothing flashes by
    merged: list[str] = []
    carry = ""
    for c in out:
        c = f"{carry} {c}".strip() if carry else c
        if len(c) < 16:
            carry = c
            continue
        merged.append(c)
        carry = ""
    if carry:
        merged.append(carry)
    return merged


def clean_spoken(text: str) -> str:
    text = re.sub(r"\[[^\]]*\]", "", text)  # citation markers like [1]
    text = re.sub(r"[*_#`]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def build_subtitles(events: list[dict], timeline: dict, t0: float, m, offset: float, footer: str, agent_spans, overlays: bool = False):
    """Returns (ass_text, srt_entries). Times are on the final video timeline."""
    def at(t: float) -> float:
        return m(t - t0) + offset

    lines: list[tuple[float, float, str, str]] = []  # start, end, style, text
    srt: list[tuple[float, float, str]] = []

    by_type: dict[str, list[dict]] = {}
    for e in events:
        by_type.setdefault(e["event"]["type"], []).append(e)

    # narration (product tour): its own style, no speaker label
    for n in timeline.get("narration", []):
        a, b = at(n["started_at"]), at(n["started_at"] + n["duration"]) + 0.3
        for i, c in enumerate(chunk_text(n["text"], 90)):
            pieces = chunk_text(n["text"], 90)
            total = sum(len(x) for x in pieces) or 1
            start = a + (b - a) * sum(len(x) for x in pieces[:i]) / total
            end = a + (b - a) * sum(len(x) for x in pieces[: i + 1]) / total
            lines.append((start, end, "Narr", c))
            srt.append((start, end, c))

    # user lines: what the STT heard, shown while the line is spoken
    for turn in timeline["turns"]:
        heard = turn.get("transcript") or turn["text"]
        a, b = at(turn["speak_start"]), at(turn["speak_end"]) + 0.6
        lines.append((a, b, "Sub", r"{\c&HFFC46A&\b1}You{\b0\c&HFFFFFF&}   " + heard))
        srt.append((a, b, f"You: {heard}"))

    # The server's audio.output.* events mark when audio was *sent*. What the user
    # hears is in the recorded agent track: give each response the audible spans
    # between its first audio frame and the next response's first frame.
    started = {e["event"]["payload"].get("response_id"): e["t"] for e in by_type.get("audio.output.started", [])}
    order = sorted(started.values())
    for e in by_type.get("agent.response.completed", []):
        if e.get("dir", "in") != "in":
            continue
        p = e["event"]["payload"]
        text = clean_spoken(p.get("text") or "")
        rid = p.get("response_id")
        if not text or rid not in started:
            continue
        s0 = started[rid]
        s1 = next((t for t in order if t > s0), float("inf"))
        mine = [(a, b) for a, b in agent_spans if s0 - 0.05 <= a < s1]
        if not mine:
            continue
        a_raw, b_raw = mine[0][0], mine[-1][1]
        chunks = chunk_text(text)
        total = sum(len(c) for c in chunks) or 1
        cur = a_raw
        for c in chunks:
            nxt = cur + (b_raw - a_raw) * len(c) / total
            lines.append((at(cur), at(nxt), "Sub", r"{\c&H9BE38A&\b1}Duplex{\b0\c&HFFFFFF&}   " + c))
            srt.append((at(cur), at(nxt), f"Duplex: {c}"))
            cur = nxt
        ttfa = (p.get("metrics") or {}).get("time_to_first_audio_ms")
        if ttfa and overlays:
            lines.append((at(a_raw), at(a_raw) + 4.5, "Badge",
                          f"Voice reply · first audio {ttfa / 1000:.2f} s after you stop"))

    # delegated task
    delegates = by_type.get("agent.delegate", []) if overlays else []
    for d in delegates:
        tid = d["event"]["payload"].get("task_id")
        done = next((e for e in by_type.get("task.completed", []) if e["event"]["payload"].get("task_id") == tid), None)
        end_t = done["t"] if done else timeline["end"]
        query = (d["event"]["payload"].get("query") or "").strip().rstrip(".")
        short = query if len(query) <= 44 else query[:43].rsplit(" ", 1)[0] + "…"
        lines.append((at(d["t"]), at(end_t), "Task", f"Reasoning agent working in the background: {short}" if short else "Reasoning agent working in the background…"))
        if done:
            p = done["event"]["payload"]
            result = p.get("result") or {}
            cites = result.get("citations") or result.get("sources") or []
            dur = (p.get("duration_ms") or (done["t"] - d["t"]) * 1000) / 1000
            msg = f"Delegated task done in {dur:.1f} s"
            if cites:
                msg += f" · {len(cites)} cited sources"
            lines.append((at(done["t"]), at(done["t"]) + 6, "Task", msg))

    # sped-up stretches
    return one_at_a_time(lines), one_at_a_time_srt(srt)


SUB_STYLES = ("Sub", "Narr")


def _resolve(items: list[tuple[float, float, int, object]]) -> list[tuple[float, float, int, object]]:
    """Cut overlaps so that only one caption is visible at any moment.

    Dialogue (priority 0) wins over narration (priority 1). Between two lines of the
    same priority the later one starts and the earlier one ends there. Pieces shorter
    than 0.4 s are dropped.
    """
    out: list[tuple[float, float, int, object]] = []
    for a, b, prio, payload in sorted(items, key=lambda x: (x[2], x[0])):
        pieces = [(a, b)]
        for c, d, p2, _ in out:
            nxt = []
            for x, y in pieces:
                if d <= x or c >= y:
                    nxt.append((x, y))
                    continue
                if p2 < prio or (p2 == prio and c <= x):
                    # an earlier or higher-priority caption holds [c, d]: keep what is outside it
                    if x < c:
                        nxt.append((x, c))
                    if d < y:
                        nxt.append((d, y))
                else:
                    nxt.append((x, y))
            pieces = nxt
        out += [(x, y, prio, payload) for x, y in pieces if y - x >= 0.4]
    # same priority, later start: shorten the earlier caption to end where the next begins
    out.sort(key=lambda x: x[0])
    fixed: list[tuple[float, float, int, object]] = []
    for item in out:
        if fixed and fixed[-1][1] > item[0]:
            pa, pb, pp, pl = fixed[-1]
            if item[0] - pa >= 0.4:
                fixed[-1] = (pa, item[0], pp, pl)
            else:
                fixed.pop()
        fixed.append(item)
    return fixed


def one_at_a_time(lines):
    subs = [(a, b, 0 if st == "Sub" else 1, (st, tx)) for a, b, st, tx in lines if st in SUB_STYLES]
    rest = [ln for ln in lines if ln[2] not in SUB_STYLES]
    return rest + [(a, b, payload[0], payload[1]) for a, b, _, payload in _resolve(subs)]


def one_at_a_time_srt(srt):
    items = [(a, b, 1 if not (tx.startswith("You:") or tx.startswith("Duplex:")) else 0, tx) for a, b, tx in srt]
    return [(a, b, tx) for a, b, _, tx in _resolve(items)]


def write_ass(path: Path, lines, total: float, footer: str, sped: list[tuple[float, float, float]]) -> None:
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Ubuntu Sans,46,&H00FFFFFF,&H00FFFFFF,&H90000000,&H90000000,0,0,0,0,100,100,0,0,3,14,0,2,160,160,96,1
Style: Badge,Ubuntu Sans,32,&H00FFFFFF,&H00FFFFFF,&H00A04E1F,&H00A04E1F,1,0,0,0,100,100,0,0,3,12,0,9,40,40,96,1
Style: Task,Ubuntu Sans,32,&H00FFFFFF,&H00FFFFFF,&H00805A00,&H00805A00,1,0,0,0,100,100,0,0,3,12,0,9,40,40,170,1
Style: Narr,Ubuntu Sans,44,&H00FFFFFF,&H00FFFFFF,&HB0402018,&HB0402018,0,1,0,0,100,100,0,0,3,16,0,2,160,160,96,1
Style: Footer,Ubuntu Sans,24,&H00E6E6E6,&H00E6E6E6,&HA0000000,&HA0000000,0,0,0,0,100,100,0,0,3,8,0,1,24,24,18,1
Style: Speed,Ubuntu Sans,30,&H00FFFFFF,&H00FFFFFF,&H00303030,&H00303030,1,0,0,0,100,100,0,0,3,10,0,3,40,40,18,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    body = []
    for a, b, style, text in sorted(lines):
        body.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{style},,0,0,0,,{text}")
    if footer:
        body.append(f"Dialogue: 0,{ass_time(TITLE_S)},{ass_time(total - END_S)},Footer,,0,0,0,,{footer}")
    for a, b, s in sped:
        body.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Speed,,0,0,0,,▶▶ {s:g}× (waiting, nothing cut)")
    path.write_text(head + "\n".join(body) + "\n")


# ----------------------------------------------------------------- cards

CARD_CSS = """
body{margin:0;width:1920px;height:1080px;display:flex;align-items:center;justify-content:center;
 background:radial-gradient(1200px 700px at 30% 20%,#1d2a52 0%,#0b1020 60%,#070a14 100%);
 font-family:'Ubuntu Sans','Noto Sans',sans-serif;color:#eef2ff}
.wrap{width:1500px}
h1{font-size:92px;margin:0 0 16px;letter-spacing:-1px}
h2{font-size:40px;font-weight:400;margin:0 0 40px;color:#b9c3e6}
.tags{display:flex;gap:16px;flex-wrap:wrap}
.tag{font-size:28px;padding:10px 20px;border-radius:999px;background:#ffffff14;border:1px solid #ffffff26}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:22px 48px;margin-top:10px}
.m{padding:22px 26px;border-radius:18px;background:#ffffff0f;border:1px solid #ffffff1f}
.v{font-size:52px;font-weight:700;color:#8ae39b}
.l{font-size:26px;color:#c9d2f0;margin-top:6px}
.foot{margin-top:36px;font-size:24px;color:#8d98bf}
"""


async def render_cards(out: Path, metrics: dict) -> tuple[Path, Path]:
    from playwright.async_api import async_playwright

    tags = "".join(f'<div class="tag">{t}</div>' for t in metrics.get("tags", []))
    title_html = f"""<html><head><style>{CARD_CSS}</style></head><body><div class="wrap">
<h1>{metrics['title']}</h1><h2>{metrics['subtitle']}</h2><div class="tags">{tags}</div></div></body></html>"""
    cells = "".join(f'<div class="m"><div class="v">{r["value"]}</div><div class="l">{r["label"]}</div></div>'
                    for r in metrics["results"])
    end_html = f"""<html><head><style>{CARD_CSS}</style></head><body><div class="wrap">
<h2 style="margin-bottom:24px">{metrics.get('end_heading', 'Results')}</h2><div class="grid">{cells}</div>
<div class="foot">{metrics.get('footnote', '')}</div></div></body></html>"""
    title_png, end_png = out / "card-title.png", out / "card-end.png"
    async with async_playwright() as p:
        b = await p.chromium.launch()
        page = await b.new_page(viewport={"width": 1920, "height": 1080})
        for html, path in ((title_html, title_png), (end_html, end_png)):
            await page.set_content(html)
            await page.wait_for_timeout(300)
            await page.screenshot(path=str(path))
        await b.close()
    return title_png, end_png


# ----------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="demo/video")
    ap.add_argument("--metrics", default="demo/video/metrics.json")
    ap.add_argument("--encoder", default="libx264", help="libx264 or h264_nvenc")
    args = ap.parse_args()
    out = Path(args.out)
    raw = out / "raw"
    timeline = json.loads((raw / "timeline.json").read_text())
    events = [json.loads(line) for line in (raw / "events.jsonl").read_text().splitlines() if line.strip()]
    metrics = json.loads(Path(args.metrics).read_text())

    t0 = timeline["video_t0"]
    t_start = timeline["page_ready"] - t0 - 0.3  # skip the blank first frames
    t_end = timeline["end"] - t0
    mix, voiced, agent_spans = build_mix(timeline, raw, t0, timeline["end"])
    # Speed-ups are only used when they can be labelled on screen (overlays on); otherwise real time.
    planned = plan_segments(voiced, t_end) if metrics.get("overlays", False) else [(0.0, t_end, 1.0)]
    segments = [(a, b, s) for a, b, s in planned if b > t_start]
    segments = [(max(a, t_start), b, s) for a, b, s in segments]
    m0 = mapper(segments)
    m = lambda t: m0(t) - m0(t_start)  # noqa: E731
    body_len = m(t_end)
    total = TITLE_S + body_len + END_S

    audio = apply_segments_audio(mix, segments)
    audio = np.concatenate([np.zeros(int(TITLE_S * RATE)), audio, np.zeros(int(END_S * RATE))])
    wav = out / "mix.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(audio, -32768, 32767).astype("<i2").tobytes())

    lines, srt = build_subtitles(events, timeline, t0, m, TITLE_S, metrics.get("footer", ""), agent_spans, metrics.get("overlays", False))
    sped = [(TITLE_S + m(a), TITLE_S + m(b), s) for a, b, s in segments if s != 1.0]
    ass = out / "subs.ass"
    write_ass(ass, lines, total, metrics.get("footer", ""), sped if metrics.get("overlays", False) else [])
    # Captions are burned in. The .srt goes in a subfolder with another name, so players
    # do not load it automatically and show a second set of subtitles on top.
    (out / "captions").mkdir(exist_ok=True)
    with (out / "captions" / "captions-for-upload.srt").open("w") as f:
        for i, (a, b, text) in enumerate(sorted(srt), 1):
            f.write(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")

    title_png, end_png = asyncio.run(render_cards(out, metrics))

    # video: title card, body segments (some sped up), end card, then subtitles over everything
    fc = [f"[0:v]scale=1920:1080,fps={FPS},trim=duration={TITLE_S},setpts=PTS-STARTPTS,format=yuv420p[title]"]
    seg_labels = []
    for i, (a, b, s) in enumerate(segments):
        fc.append(f"[1:v]trim=start={a:.3f}:end={b:.3f},setpts=(PTS-STARTPTS)/{s},fps={FPS},scale=1920:1080,format=yuv420p[s{i}]")
        seg_labels.append(f"[s{i}]")
    fc.append(f"[2:v]scale=1920:1080,fps={FPS},trim=duration={END_S},setpts=PTS-STARTPTS,format=yuv420p[end]")
    fc.append(f"[title]{''.join(seg_labels)}[end]concat=n={len(segments) + 2}:v=1:a=0[cat]")
    fc.append(f"[cat]ass={ass.as_posix()}[v]")
    enc = ["-c:v", "h264_nvenc", "-preset", "p6", "-cq", "21", "-b:v", "0"] if args.encoder == "h264_nvenc" \
        else ["-c:v", "libx264", "-preset", "slow", "-crf", "20"]
    final = out / "duplexai-demo.mp4"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-loop", "1", "-framerate", str(FPS), "-t", str(TITLE_S), "-i", str(title_png),
        "-i", str(raw / "screen.mp4"),
        "-loop", "1", "-framerate", str(FPS), "-t", str(END_S), "-i", str(end_png),
        "-i", str(wav),
        "-filter_complex", ";".join(fc),
        "-map", "[v]", "-map", "3:a", *enc, "-pix_fmt", "yuv420p",
        # Loud, even speech in stereo: compress so quiet voices come up, normalise to about -11 LUFS,
        # limit below 0 dBFS, and duplicate the mono mix to both channels (some players drop mono AAC).
        "-af", "acompressor=threshold=-28dB:ratio=4:attack=5:release=120:makeup=10dB,dynaudnorm=f=200:g=11:p=0.95:m=20,"
               "loudnorm=I=-10:TP=-1:LRA=7,alimiter=limit=0.94:level=disabled,aresample=48000,pan=stereo|c0=c0|c1=c0",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-movflags", "+faststart", "-shortest", str(final),
    ]
    subprocess.run(cmd, check=True)
    print(f"wrote {final} ({total:.1f}s planned); segments: " +
          ", ".join(f"{a:.1f}-{b:.1f}@{s:g}x" for a, b, s in segments))
    return 0


if __name__ == "__main__":
    sys.exit(main())
