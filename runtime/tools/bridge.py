"""Shared MCP handlers for the standalone HTTP and stdio transports."""

from contextlib import asynccontextmanager
from typing import Any

import grpc
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from runtime.guardrails import SANDBOX_TOOLS as EXEC
from runtime.transport.grpc_local import channel

from .router import READ_PREFIX, ToolRouter, tool_schema

__all__ = ["EXEC", "READ_PREFIX", "create_server", "main", "tool_schema"]


@asynccontextmanager
async def tool_session(_server):
    """The MCP SDK runs this context once per connection, including HTTP sessions."""
    async with (
        channel("Registry") as registry,
        channel("Reads") as reads,
        channel("Sandbox") as sandbox,
    ):
        router = ToolRouter(registry, reads, sandbox=sandbox)
        try:
            yield router
        finally:
            router.close()


def create_server() -> Server:
    app = Server("session-tools", lifespan=tool_session)

    @app.list_tools()
    async def listing() -> list[Tool]:
        return await app.request_context.lifespan_context.list_tools()

    @app.call_tool()
    async def call(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        router = app.request_context.lifespan_context
        try:
            output = await router.call(name, arguments)
        except (grpc.RpcError, TimeoutError):
            raise ValueError("Tool unavailable or denied") from None
        return [TextContent(type="text", text=output)]

    return app


async def main() -> None:
    app = create_server()
    async with stdio_server() as streams:
        await app.run(*streams, app.create_initialization_options())
