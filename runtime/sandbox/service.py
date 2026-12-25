"""Keep the private VM socket local to one bidirectional gRPC stream."""

import asyncio
import logging
import signal
from collections.abc import AsyncIterator

import grpc
from google.protobuf.struct_pb2 import Struct

from runtime.transport.grpc_local import message, serve
from settings import get_settings

from . import vsock as microvm
from .lifecycle import machine
from .telemetry import SessionMetrics, logger


async def session(
    requests: AsyncIterator[Struct], ctx: grpc.aio.ServicerContext
) -> AsyncIterator[Struct]:
    metrics = SessionMetrics()
    metrics.emit("starting")
    outcome = "failed"
    try:
        async with asyncio.timeout(get_settings().sandbox.SESSION_TIMEOUT), machine() as socket:
            metrics.emit("ready")
            yield message(ready=True)
            async for request in requests:
                if set(request) != {"name", "code"}:
                    raise ValueError("Invalid sandbox request")
                output = await microvm.invoke(socket, request["name"], {"code": request["code"]})
                metrics.commands += 1
                yield message(output=output)
        outcome = "closed"
    except (asyncio.CancelledError, GeneratorExit):
        outcome = "cancelled"
        raise
    except TimeoutError:
        outcome = "timeout"
        await ctx.abort(grpc.StatusCode.DEADLINE_EXCEEDED, "Sandbox deadline exceeded")
    except Exception:
        await ctx.abort(grpc.StatusCode.FAILED_PRECONDITION, "Sandbox unavailable")
    finally:
        metrics.emit(outcome)


async def main() -> None:
    handler = logging.StreamHandler()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    loop = asyncio.get_running_loop()
    worker = asyncio.create_task(serve("Sandbox", {"Session": session}, streaming=True))
    shutdown = asyncio.Event()

    def stop() -> None:
        if not shutdown.is_set():
            shutdown.set()
            worker.cancel()

    loop.add_signal_handler(signal.SIGTERM, stop)
    try:
        await worker
    except asyncio.CancelledError:
        if not shutdown.is_set():
            raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        logger.removeHandler(handler)
