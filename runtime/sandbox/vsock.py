"""Send one command over Firecracker VSOCK. No local execution fallback."""

import asyncio
import json

from runtime.guardrails import SANDBOX_TOOLS, validate_code
from settings import get_settings

TOOLS = SANDBOX_TOOLS


async def invoke(path: str, name: str, args: dict) -> str:
    """Validate before connecting, then exchange one newline-delimited request."""
    code = validate_code(name, args)
    limits = get_settings().sandbox
    request = {
        "kind": name.removeprefix("run_"),
        "code": code,
        "timeout": limits.COMMAND_TIMEOUT,
        "output_bytes": limits.COMMAND_OUTPUT_BYTES,
    }
    async with asyncio.timeout(limits.COMMAND_TIMEOUT + 4):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            writer.write(b"CONNECT 5000\n")
            await writer.drain()
            if not (await reader.readline()).startswith(b"OK "):
                raise ConnectionError("Guest unavailable")

            writer.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
            return (await reader.readuntil(b"\n")).decode()
        finally:
            writer.close()
            await writer.wait_closed()
