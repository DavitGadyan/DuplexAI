"""MCP client support (spec §10.4).

Operators configure MCP servers per project in the ``mcp_servers`` table. At
start-up the Reasoning Agent connects to each enabled server, discovers its
tools, normalizes their schemas and registers the allowlisted ones with the
Tool Gateway under the name ``mcp.<server>.<tool>``. From then on an MCP tool is
an ordinary gateway tool: same allowlists, validation, timeouts, approval and
audit as a built-in one.

Server commands and URLs come from operator configuration only, never from
model output. HTTP servers must be internal hosts under the same rule as
inference endpoints. Credentials are referenced by environment variable name
(``secret_ref``) and are never stored or logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from dataclasses import dataclass
from typing import Any

from duplex_core.config import PlatformConfig
from duplex_core.logging import get_logger

from .gateway import ToolContext, ToolResult, ToolSpec

log = get_logger("mcp")

CONNECT_TIMEOUT_S = 15


@dataclass
class McpServerConfig:
    server_id: str
    organization_id: str
    project_id: str
    name: str
    transport: str  # stdio | http
    command: list[str]
    url: str | None
    secret_ref: str | None
    tool_allowlist: list[str]


def _read_only(tool: Any) -> bool:
    return bool(getattr(getattr(tool, "annotations", None), "read_only_hint", False))


def normalize_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    """MCP input schemas are JSON Schema already; make the object shape explicit and closed."""
    schema = dict(schema or {})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    schema.setdefault("additionalProperties", False)
    schema.pop("$schema", None)
    return schema


class _Connection:
    """Owns one MCP client session for its whole life inside a single task
    (the SDK's context managers must be entered and exited from the same task)."""

    def __init__(self, config: McpServerConfig, platform: PlatformConfig):
        self.config = config
        self._platform = platform
        self.session = None
        self.tools: list[Any] = []
        self.error: str | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def start(self) -> bool:
        self._task = asyncio.create_task(self._run(), name=f"mcp-{self.config.name}")
        try:
            await asyncio.wait_for(self._ready.wait(), CONNECT_TIMEOUT_S)
        except TimeoutError:
            self.error = "connection timed out"
        return self.session is not None

    async def _run(self) -> None:
        from mcp import ClientSession

        try:
            async with contextlib.AsyncExitStack() as stack:
                if self.config.transport == "stdio":
                    from mcp import StdioServerParameters
                    from mcp.client.stdio import stdio_client

                    if not self.config.command:
                        raise ValueError("stdio server has no command")
                    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": os.environ.get("PYTHONPATH", "")}
                    if self.config.secret_ref and os.environ.get(self.config.secret_ref):
                        env[self.config.secret_ref] = os.environ[self.config.secret_ref]
                    params = StdioServerParameters(command=self.config.command[0], args=self.config.command[1:], env=env)
                    read, write = await stack.enter_async_context(stdio_client(params))
                else:
                    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

                    # Same internal-host rule as model endpoints; external tool hosts need an explicit allowlist entry.
                    self._platform.check_endpoint(f"mcp.{self.config.name}", self.config.url)
                    headers = {}
                    if self.config.secret_ref and os.environ.get(self.config.secret_ref):
                        headers["Authorization"] = f"Bearer {os.environ[self.config.secret_ref]}"
                    http_client = create_mcp_http_client(headers=headers)
                    read, write = await stack.enter_async_context(streamable_http_client(self.config.url, http_client=http_client))
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                self.tools = list((await session.list_tools()).tools)
                self.session = session
                self._ready.set()
                await self._stop.wait()
        except Exception as exc:  # noqa: BLE001 - a broken MCP server must not stop the worker
            self.error = f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:300]
            log.warning("mcp_connect_failed", server=self.config.name, error=self.error)
        finally:
            self.session = None
            self._ready.set()

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, 5)


class McpManager:
    def __init__(self, platform: PlatformConfig):
        self._platform = platform
        self._connections: dict[str, _Connection] = {}

    async def connect(self, servers: list[McpServerConfig]) -> dict[str, ToolSpec]:
        """Connect to every server and return gateway tool specs for the allowlisted tools."""
        specs: dict[str, ToolSpec] = {}
        for config in servers:
            conn = _Connection(config, self._platform)
            self._connections[config.server_id] = conn
            if not await conn.start():
                continue
            for tool in conn.tools:
                if config.tool_allowlist and tool.name not in config.tool_allowlist:
                    continue  # discovered but not allowlisted: never registered
                name = f"mcp.{config.name}.{tool.name}"
                specs[name] = ToolSpec(
                    name=name,
                    description=(tool.description or "")[:500],
                    input_schema=normalize_schema(tool.input_schema),
                    handler=self._handler(conn, tool.name, config),
                    kind="mcp",
                    # MCP tools are treated as side-effecting unless the server marks them read-only.
                    side_effect=not _read_only(tool),
                    requires_approval=not _read_only(tool),
                    timeout_ms=15_000,
                )
            log.info("mcp_connected", server=config.name, discovered=len(conn.tools),
                     registered=sum(1 for n in specs if n.startswith(f"mcp.{config.name}.")))
        return specs

    def _handler(self, conn: _Connection, tool_name: str, config: McpServerConfig):
        async def handler(arguments: dict[str, Any], ctx: ToolContext) -> ToolResult:
            # A project can only ever reach its own MCP servers.
            if ctx.organization_id != config.organization_id or ctx.project_id != config.project_id:
                return ToolResult(False, error={"code": "tool_not_permitted", "message": "tool belongs to another project", "retryable": False})
            if conn.session is None:
                return ToolResult(False, error={"code": "mcp_unavailable", "message": f"MCP server '{config.name}' is not connected", "retryable": True})
            result = await conn.session.call_tool(tool_name, arguments)
            texts = [c.text for c in getattr(result, "content", []) if getattr(c, "type", "") == "text"]
            if getattr(result, "is_error", False):
                return ToolResult(False, error={"code": "mcp_tool_error", "message": " ".join(texts)[:300] or "tool reported an error", "retryable": False})
            data: Any = getattr(result, "structured_content", None)
            if data is None:
                joined = "\n".join(texts)
                try:
                    data = json.loads(joined)
                except (json.JSONDecodeError, TypeError):
                    data = {"text": joined}
            return ToolResult(True, data=data, summary=f"{config.name}.{tool_name} returned {len(json.dumps(data, default=str))} bytes")

        return handler

    def health(self) -> dict[str, dict[str, Any]]:
        return {
            sid: {"name": c.config.name, "healthy": c.session is not None, "tools": [t.name for t in c.tools], "error": c.error}
            for sid, c in self._connections.items()
        }

    async def close(self) -> None:
        for conn in self._connections.values():
            await conn.stop()
        self._connections.clear()
