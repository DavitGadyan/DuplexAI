"""Foreground dialogue agent: the compact local model behind Agent 1 (spec §22.2, §22.3).

One streaming, grammar-constrained call per user turn decides the route and
produces the spoken text. The model only *proposes*: which routes are even
offered is decided here from session state (no ``cancel_task`` when nothing is
running, no ``delegate`` outside hybrid mode), and whatever it returns is
validated and executed by deterministic code in the session.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from duplex_adapters import ChatMessage, LLMProvider
from duplex_agent_contracts import VoiceDecision, VoiceRoute, voice_decision_schema
from duplex_core.logging import get_logger
from pydantic import ValidationError

from .text import JsonStringFieldStream

log = get_logger("foreground")

DEFAULT_PERSONA = "You are Duplex, a voice assistant built into a business application."

# The static part of the system prompt. It never changes within a deployment, so the
# local model server can reuse its cached prefix across turns and sessions. Everything
# that varies per turn is appended after it.
_STATIC_RULES = """You are a voice assistant. The user is talking to you out loud and hears your reply as speech.

Rules for what you say:
- Spoken language only: short, natural sentences. No lists, no markdown, no symbols.
- One or two sentences unless the user asks for detail.
- Never invent facts, numbers or results.

You work with a background agent. You cannot see documents, reports, numbers, calendars or any company data yourself. The background agent can, and it can also schedule and change things.

Reply with one JSON object: {"route", "say", "query", "target"}.
- delegate: the user wants something looked up, found, compared, analysed, summarised or explained from company data or documents, or wants something scheduled, created or changed. Say a brief acknowledgement and put a complete task description in "query". Never answer these yourself, and never say you lack access: delegate instead.
- answer: greetings, thanks, small talk, questions about you, simple general knowledge, or something already listed under RECENT RESULTS.
- clarify: you cannot tell what the user wants at all. Ask one short question.
- update_task: a task is running and the user changes or narrows it. Put the new instruction in "query".
- cancel_task: a task is running and the user wants it stopped.
- navigate: the user asks to open or go to a page. Put the page key in "target".
Leave "query" and "target" as empty strings when the route does not use them.

Examples:
User: Hi there. -> {"route":"answer","say":"Hello! How can I help?","query":"","target":""}
User: Why did churn go up last quarter? -> {"route":"delegate","say":"I'll look into that now.","query":"Explain why churn increased last quarter.","target":""}
User: Summarise the onboarding guide. -> {"route":"delegate","say":"Sure, give me a moment.","query":"Summarise the onboarding guide.","target":""}
User: Book a call with sales on Monday at nine. -> {"route":"delegate","say":"I'll set that up.","query":"Schedule a call with sales on Monday at nine.","target":""}
User: Open the settings page. -> {"route":"navigate","say":"Opening settings.","query":"","target":"settings"}
User (task running): Only look at Europe. -> {"route":"update_task","say":"Got it, I'll narrow it down.","query":"Only look at Europe.","target":""}
User (task running): Never mind, stop that. -> {"route":"cancel_task","say":"Okay, I've stopped it.","query":"","target":""}
User: Handle it. -> {"route":"clarify","say":"Which thing would you like me to handle?","query":"","target":""}"""


@dataclass
class ForegroundContext:
    user_text: str
    history: list[dict[str, str]] = field(default_factory=list)
    app_context: dict[str, Any] = field(default_factory=dict)
    active_tasks: list[dict[str, Any]] = field(default_factory=list)
    recent_results: list[dict[str, str]] = field(default_factory=list)
    pages: dict[str, str] = field(default_factory=dict)
    allow_delegate: bool = True
    persona: str = DEFAULT_PERSONA
    language: str = "en"


@dataclass
class RouteChosen:
    route: VoiceRoute


@dataclass
class SayDelta:
    text: str


@dataclass
class DecisionReady:
    decision: VoiceDecision
    raw: str


ForegroundEvent = RouteChosen | SayDelta | DecisionReady


def available_routes(ctx: ForegroundContext) -> list[VoiceRoute]:
    routes = [VoiceRoute.ANSWER, VoiceRoute.CLARIFY]
    if ctx.allow_delegate:
        routes.append(VoiceRoute.DELEGATE)
        if ctx.active_tasks:
            routes += [VoiceRoute.UPDATE_TASK, VoiceRoute.CANCEL_TASK]
    if ctx.pages:
        routes.append(VoiceRoute.NAVIGATE)
    return routes


def build_messages(ctx: ForegroundContext, routes: list[VoiceRoute]) -> list[ChatMessage]:
    # Static block first (cacheable prefix), then everything that varies by agent or turn.
    lines = [_STATIC_RULES, "", "ABOUT YOU: " + ctx.persona]
    lines.append("ROUTES AVAILABLE NOW: " + ", ".join(r.value for r in routes))
    lines.append(f"REPLY LANGUAGE: {ctx.language}")
    if ctx.pages:
        lines.append("PAGES: " + ", ".join(sorted(ctx.pages)))
    if ctx.app_context:
        lines.append("APPLICATION CONTEXT: " + json.dumps(ctx.app_context, ensure_ascii=False, default=str)[:1200])
    if ctx.active_tasks:
        lines.append("ACTIVE TASKS:")
        for t in ctx.active_tasks:
            extra = f" (constraints: {'; '.join(t['constraints'])})" if t.get("constraints") else ""
            lines.append(f"- [{t['status']}] {t['query'][:200]}{extra}")
    else:
        lines.append("ACTIVE TASKS: none")
    if ctx.recent_results:
        lines.append("RECENT RESULTS (already told to the user; you may refer to them):")
        lines += [f"- {r['query'][:120]} -> {r['answer'][:400]}" for r in ctx.recent_results[-3:]]

    messages = [ChatMessage("system", "\n".join(lines))]
    for turn in ctx.history:
        role = "assistant" if turn["role"] == "assistant" else "user"
        if not turn.get("text"):
            continue
        # Merge consecutive same-role turns (an interrupted user who speaks again).
        if len(messages) > 1 and messages[-1].role == role:
            messages[-1] = ChatMessage(role, messages[-1].content + " " + turn["text"])
        else:
            messages.append(ChatMessage(role, turn["text"]))
    if len(messages) > 1 and messages[-1].role == "user":
        messages[-1] = ChatMessage("user", messages[-1].content + " " + ctx.user_text)
    else:
        messages.append(ChatMessage("user", ctx.user_text))
    return messages


class ForegroundAgent:
    def __init__(self, llm: LLMProvider, *, max_say_chars: int = 600):
        self._llm = llm
        self._max_say_chars = max_say_chars

    @property
    def source(self) -> str:
        return self._llm.source

    async def decide(self, ctx: ForegroundContext) -> AsyncIterator[ForegroundEvent]:
        """Yield the route as soon as it is known, then speech deltas, then the full decision."""
        routes = available_routes(ctx)
        schema = voice_decision_schema(routes, sorted(ctx.pages))
        route_stream = JsonStringFieldStream("route")
        say_stream = JsonStringFieldStream("say")
        raw_parts: list[str] = []
        route_sent = False
        async for delta in self._llm.stream_chat(build_messages(ctx, routes), json_schema=schema, purpose="voice_decision"):
            raw_parts.append(delta)
            route_stream.feed(delta)
            if not route_sent and route_stream.done:
                route_sent = True
                yield RouteChosen(_coerce_route(route_stream.value, routes))
            if route_sent:
                text = say_stream.feed(delta)
                if text and len(say_stream.value) <= self._max_say_chars:
                    yield SayDelta(text)
        raw = "".join(raw_parts)
        decision = _parse_decision(raw, routes, say_stream.value[: self._max_say_chars])
        if not route_sent:
            yield RouteChosen(decision.route)
            if decision.say:
                yield SayDelta(decision.say)
        yield DecisionReady(decision, raw)

    async def warm_up(self) -> float:
        """Evaluate the static prompt once so the model server caches it. Returns seconds taken.

        Without this the first user turn after a restart pays for the whole prompt."""
        import time

        started = time.perf_counter()
        async for _ in self.decide(ForegroundContext(user_text="Hello.")):
            pass
        return time.perf_counter() - started

    async def summarize_result(self, *, request: str, result: dict[str, Any], language: str = "en") -> AsyncIterator[str]:
        """Turn the Reasoning Agent's structured result into two or three spoken sentences."""
        findings = "; ".join(f.get("claim", "") for f in result.get("key_findings", [])[:4])
        confidence = result.get("confidence", 0.5)
        system = (
            "You turn an analysis result into speech for a voice assistant. "
            "Say the conclusion in two or three short, natural sentences. No lists, no markdown, "
            "no source names or page numbers. Use only facts from the result. "
            + ("Mention that the evidence is limited. " if confidence < 0.5 else "")
            + f"Reply in language: {language}."
        )
        user = (
            f"REQUEST: {request[:400]}\n"
            f"ANSWER: {str(result.get('answer', ''))[:1200]}\n"
            f"KEY FINDINGS: {findings[:800] or 'none'}\n"
        )
        async for delta in self._llm.stream_chat(
            [ChatMessage("system", system), ChatMessage("user", user)], purpose="voice_summary", max_tokens=160
        ):
            yield delta


def _coerce_route(value: str, routes: list[VoiceRoute]) -> VoiceRoute:
    try:
        route = VoiceRoute(value)
    except ValueError:
        return VoiceRoute.ANSWER
    return route if route in routes else VoiceRoute.ANSWER


def _parse_decision(raw: str, routes: list[VoiceRoute], say_fallback: str) -> VoiceDecision:
    try:
        decision = VoiceDecision.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError):
        # The grammar makes this rare (truncation at max_tokens). Keep what was spoken.
        log.warning("voice_decision_unparseable", size=len(raw))
        return VoiceDecision(route=VoiceRoute.ANSWER, say=say_fallback)
    if decision.route not in routes:
        decision = decision.model_copy(update={"route": VoiceRoute.ANSWER, "query": "", "target": ""})
    return decision
