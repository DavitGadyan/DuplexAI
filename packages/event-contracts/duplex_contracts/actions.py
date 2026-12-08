"""Agent-to-application action catalogue (spec §5).

An action is a *typed request* the agent sends to the client application. The
client decides how to render it. The agent can never send code: only a
registered name plus a payload that validates against that name's JSON Schema.

``DEFAULT_ACTIONS`` is the platform baseline. Projects store their own copies
(``action_definitions`` table) and may tighten schemas or disable actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ActionKind = Literal["presentation", "side_effect"]


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str
    payload_schema: dict[str, Any]
    # Presentation actions only change what the user sees. Side-effect actions
    # start or stop real work and are consequential (spec §5.3).
    kind: ActionKind = "presentation"
    requires_confirmation: bool = False
    # Roles allowed to trigger it. Checked against the session participant's role.
    allowed_roles: tuple[str, ...] = field(default=("user", "analyst", "admin"))


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_STR = {"type": "string", "maxLength": 2000}
_SHORT = {"type": "string", "maxLength": 200}
_ID = {"type": "string", "maxLength": 120, "pattern": r"^[A-Za-z0-9_.:\-/]+$"}

_CITATION = _obj(
    {"source_id": _ID, "locator": _SHORT, "title": _SHORT, "quote": _STR},
    ["source_id"],
)

DEFAULT_ACTIONS: tuple[ActionSpec, ...] = (
    ActionSpec(
        "ui.show_card",
        "Show a result card with findings and sources.",
        _obj(
            {
                "card_id": _ID,
                "title": _SHORT,
                "body": _STR,
                "findings": {
                    "type": "array",
                    "maxItems": 8,
                    "items": _obj(
                        {"claim": _STR, "evidence": {"type": "array", "maxItems": 8, "items": _SHORT}},
                        ["claim"],
                    ),
                },
                "citations": {"type": "array", "maxItems": 12, "items": _CITATION},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "task_id": _ID,
                "follow_up": _STR,
            },
            ["title"],
        ),
    ),
    ActionSpec(
        "ui.update_component",
        "Update a registered component's props, for example a chart filter.",
        _obj(
            {"component_id": _ID, "props": {"type": "object", "maxProperties": 20}},
            ["component_id", "props"],
        ),
    ),
    ActionSpec(
        "ui.navigate",
        "Navigate to an application route. Only relative paths are accepted.",
        _obj({"path": {"type": "string", "maxLength": 200, "pattern": r"^/[A-Za-z0-9_\-/]*$"}}, ["path"]),
    ),
    ActionSpec(
        "ui.highlight",
        "Draw attention to a registered element.",
        _obj({"target": _ID, "note": _SHORT, "duration_ms": {"type": "integer", "minimum": 500, "maximum": 30000}}, ["target"]),
    ),
    ActionSpec(
        "ui.open_modal",
        "Open a registered modal, for example a source document viewer.",
        _obj({"modal": _ID, "props": {"type": "object", "maxProperties": 20}}, ["modal"]),
    ),
    ActionSpec(
        "ui.populate_form",
        "Fill fields of a registered form. Does not submit it.",
        _obj(
            {
                "form_id": _ID,
                "values": {
                    "type": "object",
                    "maxProperties": 30,
                    "additionalProperties": {"type": ["string", "number", "boolean", "null"]},
                },
            },
            ["form_id", "values"],
        ),
    ),
    ActionSpec(
        "ui.request_confirmation",
        "Ask the user to approve or reject a consequential step.",
        _obj(
            {
                "title": _SHORT,
                "message": _STR,
                "confirm_label": _SHORT,
                "reject_label": _SHORT,
                "details": {"type": "object", "maxProperties": 20},
            },
            ["title", "message"],
        ),
    ),
    ActionSpec(
        "workflow.start",
        "Start a registered application workflow.",
        _obj({"workflow": _ID, "input": {"type": "object", "maxProperties": 30}}, ["workflow"]),
        kind="side_effect",
        requires_confirmation=True,
        allowed_roles=("analyst", "admin"),
    ),
    ActionSpec(
        "workflow.cancel",
        "Cancel a running application workflow.",
        _obj({"workflow_run_id": _ID, "reason": _SHORT}, ["workflow_run_id"]),
        kind="side_effect",
        requires_confirmation=True,
        allowed_roles=("analyst", "admin"),
    ),
    ActionSpec(
        "notification.show",
        "Show a transient notification.",
        _obj(
            {"level": {"type": "string", "enum": ["info", "success", "warning", "error"]}, "title": _SHORT, "message": _STR},
            ["title"],
        ),
    ),
)

DEFAULT_ACTION_INDEX: dict[str, ActionSpec] = {a.name: a for a in DEFAULT_ACTIONS}

APP_EVENT_NAMES: tuple[str, ...] = (
    "app.page_changed",
    "app.user_selection",
    "app.form_updated",
    "app.context_updated",
    "app.user_confirmed",
    "app.user_rejected",
    "app.action_completed",
    "app.action_failed",
)
