"""MOCK language models. Deterministic rule-based stand-ins for automated tests
and UI work without weights. They are not language models and must never be
presented as one: the registry marks them ``is_mock`` and the UI badges them.

Test-only directives understood inside the user text:

* ``[[delay:1500]]``  make the reasoning steps take that many milliseconds in total
* ``[[fail]]``        make the reasoning model raise a provider error
* ``[[say:...]]``     make the voice model answer with exactly that text
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from ..base import ChatMessage, LLMProvider, ProviderError

_DELEGATE_WORDS = (
    "compare", "analyze", "analyse", "why did", "why is", "why are", "report", "research",
    "investigate", "find out", "look into", "schedule", "summarize the", "summarise the",
    "break down", "explain the", "what caused", "forecast",
)
_UPDATE_WORDS = ("focus on", "instead", "only look at", "narrow", "also include", "restrict", "actually")
_CANCEL_WORDS = ("cancel", "never mind", "nevermind", "stop that", "forget it", "abort")
_NAV_WORDS = ("go to", "open the", "take me to", "navigate to", "show me the")

_DIRECTIVE = re.compile(r"\[\[(\w+)(?::([^\]]*))?\]\]")


def _directives(text: str) -> dict[str, str]:
    return {m.group(1): (m.group(2) or "") for m in _DIRECTIVE.finditer(text)}


def _strip_directives(text: str) -> str:
    return _DIRECTIVE.sub("", text).strip()


def _last_user(messages: list[ChatMessage]) -> str:
    for m in reversed(messages):
        if m.role == "user":
            return m.content
    return ""


def _between(text: str, start: str, end: str) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start))
    return text[i + len(start) : j if j >= 0 else None].strip()


class MockLLM(LLMProvider):
    """Serves every ``purpose`` used by the two agents."""

    chunk_delay_s = 0.004

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        purpose: str = "chat",
    ) -> AsyncIterator[str]:
        text = await self._respond(messages, json_schema, purpose)
        for i in range(0, len(text), 12):
            await asyncio.sleep(self.chunk_delay_s)
            yield text[i : i + 12]

    async def _respond(self, messages: list[ChatMessage], schema: dict[str, Any] | None, purpose: str) -> str:
        user = _last_user(messages)
        system = "\n".join(m.content for m in messages if m.role == "system")
        directives = _directives(user + system)
        if purpose == "voice_decision":
            return json.dumps(self._voice_decision(user, system, schema, directives))
        if purpose == "voice_summary":
            answer = _between(user, "ANSWER:", "\n") or _strip_directives(user)[:200]
            return f"Here is what I found. {answer}"
        if "fail" in directives:
            raise ProviderError(self.record.capability.value, "mock failure requested by [[fail]]", retryable=False)
        if "delay" in directives:
            # Split across the reasoning calls (plan + synthesize).
            await asyncio.sleep(max(int(directives["delay"] or 0), 0) / 2000)
        if purpose == "reason_plan":
            return json.dumps(self._plan(user))
        if purpose == "reason_synthesize":
            return json.dumps(self._synthesize(user))
        if purpose == "listener_insight":
            return json.dumps(self._insight(user))
        return f"(mock) {_strip_directives(user)[:160]}"

    # ------------------------------------------------------------------ voice

    def _voice_decision(
        self, user: str, system: str, schema: dict[str, Any] | None, directives: dict[str, str]
    ) -> dict[str, str]:
        props = (schema or {}).get("properties", {})
        routes = props.get("route", {}).get("enum", ["answer"])
        targets = [t for t in props.get("target", {}).get("enum", []) if t]
        # The user turn is the last line the voice agent appends after "USER:".
        said = _strip_directives(user.rsplit("USER:", 1)[-1]).strip()
        lowered = said.lower()
        has_active = "ACTIVE TASKS: none" not in system and "ACTIVE TASKS:" in system

        def out(route: str, say: str, query: str = "", target: str = "") -> dict[str, str]:
            if route not in routes:
                route, query, target = "answer", "", ""
            return {"route": route, "say": say, "query": query, "target": target}

        if "say" in directives:
            return out("answer", directives["say"])
        if any(w in lowered for w in _CANCEL_WORDS) and has_active:
            return out("cancel_task", "Okay, I've stopped that.")
        if any(w in lowered for w in _UPDATE_WORDS) and has_active:
            return out("update_task", "Got it, I'll adjust the analysis.", query=said)
        if any(w in lowered for w in _NAV_WORDS):
            for target in targets:
                if target.lower() in lowered:
                    return out("navigate", f"Opening {target}.", target=target)
        if any(w in lowered for w in _DELEGATE_WORDS):
            return out("delegate", "I'll look into that now.", query=user.rsplit("USER:", 1)[-1].strip())
        if not said:
            return out("clarify", "Sorry, I didn't catch that. Could you say it again?")
        if lowered.rstrip("?!. ") in {"hello", "hi", "hey"}:
            return out("answer", "Hello! How can I help?")
        return out("answer", f"You said: {said}")

    # ------------------------------------------------------------------ reasoning

    def _plan(self, user: str) -> dict[str, Any]:
        request = _strip_directives(_between(user, "REQUEST:", "\n") or user)[:300]
        tools = re.findall(r"^- ([\w.]+):", _between(user, "TOOLS:", "\n\n"), flags=re.M)
        lowered = request.lower()
        calls: list[dict[str, Any]] = []
        if "analytics.revenue" in tools and any(w in lowered for w in ("revenue", "decline", "quarter", "segment")):
            segment = next((s for s in ("enterprise", "mid-market", "smb") if s in lowered), "")
            calls.append({"tool": "analytics.revenue", "arguments": {"segment": segment} if segment else {}})
        if "calendar.schedule_review" in tools and "schedule" in lowered:
            calls.append(
                {
                    "tool": "calendar.schedule_review",
                    "arguments": {"title": "Revenue review", "when": "Friday 10:00", "attendees": ["finance-leads"]},
                }
            )
        return {"search_queries": [request], "tool_calls": calls, "needs_retrieval": "schedule" not in lowered}

    def _synthesize(self, user: str) -> dict[str, Any]:
        request = _strip_directives(_between(user, "REQUEST:", "\n") or "the request")[:200]
        constraints = _between(user, "CONSTRAINTS:", "\n")
        passages = re.findall(r"\[(?P<src>[\w\-.]+) \| (?P<loc>[^\]]*)\]\s*(?P<text>[^\n]+)", user)
        findings, citations = [], []
        for src, loc, text in passages[:3]:
            sentence = text.strip().split(". ")[0][:220]
            findings.append({"claim": sentence, "evidence": [f"{src}:{loc}"]})
            citations.append({"source_id": src, "locator": loc})
        tool_notes = _between(user, "TOOL RESULTS:", "\n\n")
        focus = f" Focus: {constraints}." if constraints and constraints != "none" else ""
        if findings:
            answer = f"Based on {len(findings)} source passage(s): {findings[0]['claim']}.{focus}"
        elif tool_notes:
            answer = f"Tool results for '{request}': {tool_notes[:200]}{focus}"
        else:
            answer = f"I could not find supporting sources for: {request}.{focus}"
        return {
            "answer": answer,
            "key_findings": findings,
            "confidence": 0.8 if findings else 0.3,
            "citations": citations,
            "suggested_follow_up": "Compare renewal rates by customer segment.",
        }

    def _insight(self, user: str) -> dict[str, Any]:
        lines = [ln.strip() for ln in _between(user, "TRANSCRIPT:", "\n\nEND").splitlines() if ln.strip()]
        actions = [
            {"text": ln.split(":", 1)[-1].strip(), "owner_label": ln.split(":", 1)[0] if ":" in ln else None}
            for ln in lines
            if any(w in ln.lower() for w in ("will ", "need to", "let's", "todo", "follow up", "action"))
        ]
        return {
            "summary": f"{len(lines)} segment(s) discussed. " + (lines[-1].split(":", 1)[-1].strip()[:160] if lines else ""),
            "topics": sorted({w.strip(".,").lower() for ln in lines for w in ln.split() if len(w) > 7})[:5],
            "action_items": actions[:5],
            "coaching": ["Confirm owners and dates for each action item."] if actions else [],
        }
