"""Open one MCP JSON-RPC connection for the lifetime of an agent job."""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from runtime.transport.grpc_local import socket_path
from settings import CONFIG, get_settings

BRIDGE_SCRIPT = Path(__file__).resolve().parents[2] / "bridge.py"


def bridge_environment() -> dict[str, str]:
    """Pass only the settings required by the MCP subprocess."""
    cfg = get_settings()
    env = {
        "MCP_CONFIG": str(CONFIG),
        "READ_SOCKET": socket_path("Reads"),
        "REGISTRY_SOCKET": socket_path("Registry"),
        "SANDBOX_SOCKET": socket_path("Sandbox"),
        "COMMAND_MAX_BYTES": str(cfg.sandbox.COMMAND_MAX_BYTES),
        "FC_BOOT_TIMEOUT": str(cfg.sandbox.FC_BOOT_TIMEOUT),
        "SESSION_TIMEOUT": str(cfg.sandbox.SESSION_TIMEOUT),
    }
    for section in (cfg.tools, cfg.rpc):
        env.update({key: str(value) for key, value in section.model_dump().items()})
    return env


@asynccontextmanager
async def bridge() -> AsyncIterator[ClientSession]:
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(BRIDGE_SCRIPT)],
        env=bridge_environment(),
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        yield session
