"""Built-in tools for the example analyst application.

Each tool is an ordinary async handler plus a JSON Schema. They show the three
kinds of tool the gateway has to handle: read-only retrieval, read-only
analytics, and a consequential action that needs human approval.
"""

from __future__ import annotations

from typing import Any, Protocol

from duplex_agent_contracts import SuggestedAction
from duplex_core import ids

from .gateway import ToolContext, ToolResult, ToolSpec

SEGMENTS = ("enterprise", "mid-market", "smb")


class DemoData(Protocol):
    async def revenue(self, org_id: str, project_id: str) -> list[dict[str, Any]]: ...
    async def schedule_review(self, org_id: str, project_id: str, review: dict[str, Any]) -> dict[str, Any]: ...


class InMemoryDemoData:
    def __init__(self, rows: list[dict[str, Any]] | None = None):
        self.rows = rows if rows is not None else list(DEMO_REVENUE)
        self.reviews: list[dict[str, Any]] = []

    async def revenue(self, org_id: str, project_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows]

    async def schedule_review(self, org_id: str, project_id: str, review: dict[str, Any]) -> dict[str, Any]:
        saved = {"review_id": ids.new_id("review"), **review}
        self.reviews.append(saved)
        return saved


class PgDemoData:
    def __init__(self, db):
        self._db = db

    async def revenue(self, org_id: str, project_id: str) -> list[dict[str, Any]]:
        from duplex_core.db import models as m
        from duplex_core.db.repo import scoped

        async with self._db.session() as s:
            rows = (
                await s.execute(scoped(m.DemoRevenue, org_id).where(m.DemoRevenue.project_id == project_id).order_by(m.DemoRevenue.quarter, m.DemoRevenue.segment))
            ).scalars().all()
            return [
                {"quarter": r.quarter, "segment": r.segment, "revenue_usd_k": r.revenue_usd_k, "customers": r.customers,
                 "renewal_rate": r.renewal_rate, "churned_arr_usd_k": r.churned_arr_usd_k}
                for r in rows
            ]

    async def schedule_review(self, org_id: str, project_id: str, review: dict[str, Any]) -> dict[str, Any]:
        from duplex_core.db import models as m

        review_id = ids.new_id("review")
        async with self._db.session() as s:
            s.add(
                m.DemoReview(
                    id=review_id, organization_id=org_id, project_id=project_id, title=review["title"], scheduled_for=review["when"],
                    attendees=review.get("attendees", []), notes=review.get("notes", ""), created_by_task=review.get("task_id"),
                )
            )
        return {"review_id": review_id, **review}


# Fictional company "Halden Systems", fiscal 2026. Consistent with demo/corpus/*.md.
DEMO_REVENUE: list[dict[str, Any]] = [
    {"quarter": "Q1", "segment": "enterprise", "revenue_usd_k": 6420, "customers": 118, "renewal_rate": 0.92, "churned_arr_usd_k": 310},
    {"quarter": "Q1", "segment": "mid-market", "revenue_usd_k": 3180, "customers": 402, "renewal_rate": 0.88, "churned_arr_usd_k": 240},
    {"quarter": "Q1", "segment": "smb", "revenue_usd_k": 1260, "customers": 1730, "renewal_rate": 0.81, "churned_arr_usd_k": 150},
    {"quarter": "Q2", "segment": "enterprise", "revenue_usd_k": 5890, "customers": 113, "renewal_rate": 0.85, "churned_arr_usd_k": 780},
    {"quarter": "Q2", "segment": "mid-market", "revenue_usd_k": 3210, "customers": 409, "renewal_rate": 0.88, "churned_arr_usd_k": 230},
    {"quarter": "Q2", "segment": "smb", "revenue_usd_k": 1310, "customers": 1795, "renewal_rate": 0.82, "churned_arr_usd_k": 140},
    {"quarter": "Q3", "segment": "enterprise", "revenue_usd_k": 5140, "customers": 104, "renewal_rate": 0.78, "churned_arr_usd_k": 1120},
    {"quarter": "Q3", "segment": "mid-market", "revenue_usd_k": 3190, "customers": 411, "renewal_rate": 0.87, "churned_arr_usd_k": 250},
    {"quarter": "Q3", "segment": "smb", "revenue_usd_k": 1370, "customers": 1862, "renewal_rate": 0.83, "churned_arr_usd_k": 130},
]


def summarize_revenue(rows: list[dict[str, Any]], segment: str | None) -> dict[str, Any]:
    quarters = sorted({r["quarter"] for r in rows})
    selected = [r for r in rows if not segment or r["segment"] == segment]
    by_segment: dict[str, dict[str, Any]] = {}
    for seg in sorted({r["segment"] for r in selected}):
        series = sorted((r for r in selected if r["segment"] == seg), key=lambda r: r["quarter"])
        first, last = series[0], series[-1]
        by_segment[seg] = {
            "revenue_by_quarter": {r["quarter"]: r["revenue_usd_k"] for r in series},
            "renewal_rate_by_quarter": {r["quarter"]: r["renewal_rate"] for r in series},
            "churned_arr_by_quarter": {r["quarter"]: r["churned_arr_usd_k"] for r in series},
            "change_usd_k": round(last["revenue_usd_k"] - first["revenue_usd_k"], 1),
            "change_pct": round((last["revenue_usd_k"] - first["revenue_usd_k"]) / first["revenue_usd_k"] * 100, 1),
        }
    totals = {q: round(sum(r["revenue_usd_k"] for r in rows if r["quarter"] == q), 1) for q in quarters}
    largest_decline = min(by_segment, key=lambda s: by_segment[s]["change_usd_k"]) if by_segment else None
    return {
        "currency": "USD thousands",
        "quarters": quarters,
        "total_by_quarter": totals,
        "total_change_usd_k": round(totals[quarters[-1]] - totals[quarters[0]], 1) if quarters else 0,
        "segments": by_segment,
        "largest_decline_segment": largest_decline,
    }


def build_builtin_tools(retriever, data: DemoData) -> dict[str, ToolSpec]:
    async def reports_search(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            passages = await retriever.search(ctx.organization_id, ctx.project_id, args["query"], int(args.get("top_k", 5)))
        except Exception as exc:
            if type(exc).__name__ != "IndexMismatch":
                raise
            # A configuration problem the operator can fix, reported as such rather than as a crash.
            return ToolResult(False, error={"code": "index_mismatch", "message": str(exc), "retryable": False})
        return ToolResult(
            True,
            data={"passages": [p.as_dict() for p in passages]},
            summary=f"{len(passages)} passage(s) from {len({p.source_id for p in passages})} document(s)",
        )

    async def reports_read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        doc = await retriever.get_document(ctx.organization_id, ctx.project_id, args["source_id"])
        if doc is None:
            return ToolResult(False, error={"code": "not_found", "message": f"no document '{args['source_id']}'", "retryable": False})
        return ToolResult(
            True,
            data={"source_id": doc.source_id, "title": doc.title, "content": doc.content[:6000]},
            summary=f"read '{doc.title}'",
            ui_hints=[SuggestedAction(name="ui.open_modal", payload={"modal": "source-viewer", "props": {"source_id": doc.source_id}})],
        )

    async def analytics_revenue(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        segment = (args.get("segment") or "").lower() or None
        summary = summarize_revenue(await data.revenue(ctx.organization_id, ctx.project_id), segment)
        focus = segment or summary["largest_decline_segment"]
        hints = []
        if focus:
            hints = [
                SuggestedAction(name="ui.update_component", payload={"component_id": "revenue-chart", "props": {"focus_segment": focus}}),
                SuggestedAction(name="ui.highlight", payload={"target": f"segment:{focus}", "note": "Largest revenue change", "duration_ms": 8000}),
            ]
        return ToolResult(
            True, data=summary, ui_hints=hints,
            summary=f"revenue {summary['total_change_usd_k']:+} k USD across {len(summary['quarters'])} quarters; "
                    f"largest decline in {summary['largest_decline_segment']}",
        )

    async def schedule_review(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        saved = await data.schedule_review(
            ctx.organization_id, ctx.project_id,
            {"title": args["title"], "when": args["when"], "attendees": args.get("attendees", []), "notes": args.get("notes", ""), "task_id": ctx.task_id},
        )
        return ToolResult(
            True, data=saved, summary=f"scheduled '{args['title']}' for {args['when']}",
            ui_hints=[
                SuggestedAction(name="ui.update_component", payload={"component_id": "reviews-list", "props": {"refresh": saved["review_id"]}}),
                SuggestedAction(name="notification.show", payload={"level": "success", "title": "Review scheduled", "message": f"{args['title']} · {args['when']}"}),
            ],
        )

    def obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required, "additionalProperties": False}

    return {
        "reports.search": ToolSpec(
            "reports.search", "Search the company report library and return the most relevant passages.",
            obj({"query": {"type": "string", "minLength": 3, "maxLength": 300}, "top_k": {"type": "integer", "minimum": 1, "maximum": 8}}, ["query"]),
            reports_search, timeout_ms=30_000, max_retries=1,
        ),
        "reports.read": ToolSpec(
            "reports.read", "Read one report by its source_id.",
            obj({"source_id": {"type": "string", "maxLength": 120, "pattern": r"^[A-Za-z0-9_\-.]+$"}}, ["source_id"]),
            reports_read, timeout_ms=10_000,
        ),
        "analytics.revenue": ToolSpec(
            "analytics.revenue", "Quarterly revenue, renewal rate and churn by customer segment. Optional segment filter.",
            obj({"segment": {"type": "string", "enum": ["", *SEGMENTS]}}, []),
            analytics_revenue, timeout_ms=10_000, max_retries=1,
        ),
        "calendar.schedule_review": ToolSpec(
            "calendar.schedule_review", "Schedule a review meeting. Creates a calendar entry, so it needs the user's approval.",
            obj(
                {
                    "title": {"type": "string", "minLength": 3, "maxLength": 200},
                    "when": {"type": "string", "minLength": 3, "maxLength": 60},
                    "attendees": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 80}},
                    "notes": {"type": "string", "maxLength": 1000},
                },
                ["title", "when"],
            ),
            schedule_review, side_effect=True, requires_approval=True, timeout_ms=10_000,
        ),
    }
