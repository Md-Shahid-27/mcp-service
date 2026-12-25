"""Keep the private VM socket local to one bidirectional gRPC stream."""

import asyncio
from collections.abc import AsyncIterator

import grpc
from google.protobuf.struct_pb2 import Struct

from runtime.transport.grpc_local import message, serve
from settings import get_settings

from . import vsock as microvm
from .lifecycle import machine


async def session(
    requests: AsyncIterator[Struct], ctx: grpc.aio.ServicerContext
) -> AsyncIterator[Struct]:
    try:
        async with asyncio.timeout(get_settings().sandbox.SESSION_TIMEOUT), machine() as socket:
            yield message(ready=True)
            async for request in requests:
                if set(request) != {"name", "code"}:
                    raise ValueError("Invalid sandbox request")
                output = await microvm.invoke(socket, request["name"], {"code": request["code"]})
                yield message(output=output)
    except Exception:
        await ctx.abort(grpc.StatusCode.FAILED_PRECONDITION, "Sandbox unavailable")


async def main() -> None:
    await serve("Sandbox", {"Session": session}, streaming=True)
