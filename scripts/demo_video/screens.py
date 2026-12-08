#!/usr/bin/env python3
"""Capture portfolio screenshots of the web app (light theme, no cursor, no subtitles).

    uv run --no-project --with playwright --with pyyaml \
        python scripts/demo_video/screens.py --url http://127.0.0.1:3100 --out <folder> [--egress egress.txt]

Runs a short live session (synthetic speech into the app's microphone path,
same as record.py) so the shots show a real transcript, the approval dialog
and a real delegated result. Every page's visible text is scanned for things
that must not be published (e-mail addresses, user or host names, API keys).
"""

from __future__ import annotations

import argparse
import asyncio
import html
import re
import socket
import sys
import time
from pathlib import Path

from playwright.async_api import async_playwright
from record import INIT_JS, EventLog, is_type

SENSITIVE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "e-mail address"),
    (re.compile(r"\bdpx_[A-Za-z0-9]{8,}"), "API key"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._-]{12,}"), "bearer token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{12,}"), "provider key"),
]


async def wait_quiet(page, ms: int = 1500, timeout_s: float = 90) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline and await page.evaluate("() => window.__demoQuietMs()") < ms:
        await page.wait_for_timeout(100)


async def scan(page, name: str, extra: list[str], findings: list[str]) -> None:
    text = await page.evaluate("() => document.body.innerText")
    for rx, label in SENSITIVE:
        for m in rx.findall(text):
            findings.append(f"{name}: {label}: {m[:12]}…")
    for word in extra:
        if word and word.lower() in text.lower():
            findings.append(f"{name}: contains '{word}'")


async def run(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    user_dir = Path(args.clips).resolve()
    extra = [socket.gethostname(), Path.home().name]
    findings: list[str] = []
    log = EventLog()
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        ctx = await browser.new_context(viewport={"width": 1920, "height": 1200}, device_scale_factor=args.scale, color_scheme="light")
        await ctx.add_init_script(INIT_JS)
        await ctx.route("**/__demo_audio/*.wav",
                        lambda route: route.fulfill(path=str(user_dir / route.request.url.rsplit("/", 1)[-1]), content_type="audio/wav"))
        page = await ctx.new_page()
        log.attach(page)
        base = args.url.rstrip("/")

        async def shot(name: str, full: bool = False) -> None:
            if full:  # fixed header and sidebar must be captured from the top of the page
                await page.evaluate("() => window.scrollTo(0, 0)")
            await page.wait_for_timeout(500)
            await page.screenshot(path=str(out / name), full_page=full, animations="disabled")
            await scan(page, name, extra, findings)
            print("saved", name)

        async def speak(clip: str) -> float:
            t = time.time()
            await page.evaluate("(u) => window.__demoSpeak(u)", f"/__demo_audio/{clip}.wav")
            return t

        # 1. workspace with a live session and a transcript
        if args.egress_only:
            await page.goto(base + "/", wait_until="networkidle")
        else:
            await live_shots(page, base, shot, speak, log)

        # 8. the network-isolation check, rendered from the real `make verify-egress` output
        if args.egress:
            await egress_shot(page, args.egress, shot)
        await browser.close()

    print("\nSENSITIVE TEXT FINDINGS:", "none" if not findings else "")
    for f in findings:
        print("  -", f)
    return 0


async def live_shots(page, base, shot, speak, log) -> None:
        await page.goto(base + "/", wait_until="networkidle")
        await page.get_by_role("button", name="Start session").first.click()
        await page.get_by_text("Live", exact=True).first.wait_for(timeout=60000)
        await page.wait_for_timeout(600)
        await page.get_by_role("button", name="Turn microphone on").first.click()
        await page.wait_for_timeout(1200)
        t = await speak("hello")
        await log.wait_for(is_type("agent.response.completed"), after=t, timeout=60)
        await wait_quiet(page)
        await shot("01-workspace-live-session.png")

        # 2. approval dialog for scheduling a review
        t = await speak("schedule")
        await page.get_by_role("dialog").first.wait_for(timeout=120000)
        try:
            await log.wait_for(is_type("agent.response.completed"), after=time.time() - 1, timeout=20)
        except TimeoutError:
            pass
        await wait_quiet(page)
        await shot("02-approval-dialog.png")
        await page.get_by_role("dialog").first.locator(".btn-primary").first.click()
        await log.wait_for(is_type("task.completed", "task.failed"), after=t, timeout=150)
        await page.wait_for_timeout(1500)
        await wait_quiet(page)

        # 3. delegated research with its cited result
        await page.get_by_role("link", name="Conversation", exact=True).first.click()
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(800)
        t = await speak("compare")
        done = await log.wait_for(is_type("task.completed", "task.failed"), after=t, timeout=150)
        try:
            await log.wait_for(is_type("agent.response.completed"), after=done["t"], timeout=120)
        except TimeoutError:
            pass
        await wait_quiet(page)
        await shot("03-delegated-result-with-citations.png", full=True)

        # 3b. the passages the agent cited, on the Reports page
        await page.get_by_role("link", name="Reports", exact=True).first.click()
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(1000)
        await shot("04-reports-cited-in-session.png", full=True)

        # console pages
        for name, link in (("05-tasks.png", "Tasks"), ("06-evaluations.png", "Evaluations"), ("07-models-local-profile.png", "Models")):
            await page.get_by_role("link", name=link, exact=True).first.click()
            await page.wait_for_load_state("networkidle")
            await page.wait_for_timeout(1000)
            await shot(name, full=True)

        end = page.get_by_role("button", name="End session")
        if await end.count():
            await end.first.click()
            await page.wait_for_timeout(800)



async def egress_shot(page, egress_path, shot) -> None:
        lines = [ln for ln in Path(egress_path).read_text().splitlines() if ln.strip().startswith("[") or "passed" in ln]
        rows = "".join(
            f'<div class="r"><span class="ok">PASS</span><span>{html.escape(ln.split("]", 1)[1].strip())}</span></div>'
            if "PASS" in ln else f'<div class="sum">{html.escape(ln.strip())}</div>' for ln in lines)
        await page.set_content(f"""<html><head><style>
body{{margin:0;background:#F6F5F2;font-family:'Ubuntu Sans','Noto Sans',sans-serif;color:#151417}}
.w{{max-width:1640px;margin:56px auto;background:#fff;border:1px solid #e3e1dc;border-radius:18px;padding:36px 44px}}
h1{{font-size:34px;margin:0 0 6px}} p{{color:#66656B;margin:0 0 24px;font-size:18px}}
.r{{display:flex;gap:16px;font:15px/1.5 'Ubuntu Mono',monospace;padding:5px 0;border-bottom:1px solid #f0eee9}}
.ok{{color:#177A3F;font-weight:700;min-width:48px}} .sum{{margin-top:18px;font:700 20px 'Ubuntu Sans',sans-serif;color:#177A3F}}
</style></head><body><div class="w"><h1>Network isolation check</h1>
<p>Output of <code>make verify-egress</code>, 8 December 2026: the model containers have no route to the internet.</p>{rows}</div></body></html>""")
        await shot("08-network-isolation-check.png", full=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:3100")
    ap.add_argument("--out", required=True)
    ap.add_argument("--clips", default="demo/tour/user")
    ap.add_argument("--egress")
    ap.add_argument("--scale", type=float, default=1.5)
    ap.add_argument("--egress-only", action="store_true")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
