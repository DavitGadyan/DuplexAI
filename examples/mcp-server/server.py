"""Example local MCP server: a small finance glossary.

Runs over stdio as a child process of the Reasoning Agent. It has no network
access and no side effects, and marks its tool read-only so the Tool Gateway
does not ask for approval.

    python examples/mcp-server/server.py
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

mcp = MCPServer("glossary")

TERMS = {
    "arr": "Annual recurring revenue: the yearly value of active subscription contracts.",
    "churned arr": "Annual recurring revenue lost in a period from contracts that ended or were not renewed.",
    "renewal rate": "The share of contracts up for renewal in a period that were renewed.",
    "net revenue retention": "Recurring revenue from existing customers now versus a year ago, including expansion and churn.",
    "per-asset pricing": "A licence model where the fee scales with the number of monitored assets rather than sites.",
    "per-site pricing": "A licence model with a fixed fee for each physical site, regardless of asset count.",
    "expansion revenue": "Additional recurring revenue from existing customers, such as add-ons or more seats.",
}


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def define(term: str) -> dict:
    """Return the definition of a finance or pricing term used in the company reports."""
    key = term.strip().lower()
    if key in TERMS:
        return {"term": key, "definition": TERMS[key], "found": True}
    close = [t for t in TERMS if key in t or t in key]
    if close:
        return {"term": close[0], "definition": TERMS[close[0]], "found": True, "matched_from": term}
    return {"term": term, "found": False, "known_terms": sorted(TERMS)}


if __name__ == "__main__":
    mcp.run()
