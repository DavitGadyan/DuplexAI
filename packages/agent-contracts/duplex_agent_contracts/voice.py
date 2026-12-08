"""Structured decision the foreground dialogue model returns for each user turn.

The model output is grammar-constrained to this shape. ``route`` comes first and
``say`` second so speech can start streaming to TTS before the rest is
generated. Everything the decision *causes* (delegation, cancellation,
navigation) is executed by deterministic code after validation.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class VoiceRoute(StrEnum):
    ANSWER = "answer"
    CLARIFY = "clarify"
    DELEGATE = "delegate"
    UPDATE_TASK = "update_task"
    CANCEL_TASK = "cancel_task"
    NAVIGATE = "navigate"


class VoiceDecision(BaseModel):
    route: VoiceRoute
    say: str = ""
    # delegate: a self-contained description of the work.
    # update_task: the new constraint to apply to the running task.
    query: str = ""
    # navigate: a registered page key. cancel/update: optional task hint.
    target: str = ""


def voice_decision_schema(routes: list[VoiceRoute], targets: list[str]) -> dict[str, Any]:
    """JSON Schema passed to the local model server as a grammar constraint.

    Property order is significant: llama.cpp emits required properties in
    declaration order, which is what lets ``say`` stream early.
    """
    return {
        "type": "object",
        "properties": {
            "route": {"type": "string", "enum": [r.value for r in routes]},
            "say": {"type": "string", "maxLength": 600},
            "query": {"type": "string", "maxLength": 400},
            "target": {"type": "string", "enum": ["", *targets]},
        },
        "required": ["route", "say", "query", "target"],
        "additionalProperties": False,
    }


class AgentTurnInput(BaseModel):
    """Input contract for any foreground or HTTP agent (spec §10.2)."""

    session_id: str
    conversation_id: str
    turn_id: str
    user_text: str
    recent_turns: list[dict[str, str]] = Field(default_factory=list)
    app_context: dict[str, Any] = Field(default_factory=dict)
    active_tasks: list[dict[str, Any]] = Field(default_factory=list)
    available_tools: list[dict[str, Any]] = Field(default_factory=list)
    language: str = "en"
