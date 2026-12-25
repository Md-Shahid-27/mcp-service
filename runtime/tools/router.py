"""Route one session's MCP calls to the read service or its private guest."""

import asyncio
from typing import Any

import grpc
from mcp.types import Tool

from runtime.guardrails import SANDBOX_TOOLS, validate_code, validate_item
from runtime.transport.grpc_local import client, message
from settings import get_settings

READ_PREFIX = "read_"


def tool_schema(name: str, description: str, argument: str, **rules: Any) -> Tool:
    """Each tool accepts exactly one string argument."""
    return Tool(
        name=name,
        description=description,
        inputSchema={
            "type": "object",
            "properties": {argument: {"type": "string", **rules}},
            "required": [argument],
            "additionalProperties": False,
        },
    )


class ToolRouter:
    def __init__(
        self,
        registry: grpc.aio.Channel,
        reads: grpc.aio.Channel,
        stream: grpc.aio.StreamStreamCall | None = None,
        *,
        sandbox: grpc.aio.Channel | None = None,
    ):
        self.discover = client(registry, "Registry/List")
        self.lookup = client(reads, "Reads/Call")
        self.sandbox = sandbox
        self.stream = stream
        self.lock = asyncio.Lock()
        self.settings = get_settings()

    async def list_tools(self) -> list[Tool]:
        """Fetch the current registry on every discovery request."""
        limits = self.settings.tools
        catalog = await self.discover(message(), timeout=limits.DISCOVERY_TIMEOUT)
        commands = [
            tool_schema(
                name,
                "Run in the session guest in /work",
                "code",
                maxLength=self.settings.sandbox.COMMAND_MAX_BYTES,
            )
            for name in SANDBOX_TOOLS
        ]
        reads = [
            tool_schema(
                READ_PREFIX + entry["name"],
                entry["description"],
                "item",
                pattern=limits.item_pattern,
            )
            for entry in catalog["tools"]
        ]
        return commands + reads

    async def call(self, name: str, arguments: dict[str, Any]) -> str:
        if name in SANDBOX_TOOLS:
            return await self._execute(name, validate_code(name, arguments))
        if name.startswith(READ_PREFIX) and set(arguments) == {"item"}:
            return await self._read(
                name.removeprefix(READ_PREFIX), validate_item(arguments["item"])
            )
        raise ValueError("Invalid tool call")

    def close(self) -> None:
        if self.stream is not None:
            self.stream.cancel()

    async def _start_guest(self):
        cfg = self.settings
        start = client(self.sandbox, "Sandbox/Session", streaming=True)
        stream = start(timeout=cfg.session_deadline)
        try:
            async with asyncio.timeout(cfg.sandbox.FC_BOOT_TIMEOUT + cfg.rpc.RPC_GRACE_SECONDS):
                reply = await stream.read()
                if reply is grpc.aio.EOF or not reply["ready"]:
                    raise ValueError("Sandbox unavailable")
            return stream
        except BaseException:
            stream.cancel()
            raise

    async def _execute(self, name: str, code: str) -> str:
        # Each write must stay paired with its own reply on this shared stream.
        async with self.lock:
            if self.stream is None:
                self.stream = await self._start_guest()
            await self.stream.write(message(name=name, code=code))
            reply = await self.stream.read()
            if reply is grpc.aio.EOF:
                raise ValueError("Sandbox unavailable")
            return reply["output"]

    async def _read(self, name: str, item: str) -> str:
        result = await self.lookup(
            message(name=name, item=item), timeout=self.settings.tools.LOOKUP_TIMEOUT
        )
        return result["value"]
