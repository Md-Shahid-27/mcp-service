"""Read-only gRPC service for approved lookup tools."""

import asyncio

import grpc
from google.protobuf.struct_pb2 import Struct

from runtime.guardrails import validate_item
from runtime.transport.grpc_local import channel, client, message, serve
from settings import get_settings

from .readonly import query


def fetch_value(dataset: str, item: str) -> str:
    cfg = get_settings()
    rows = query(
        cfg.services.EXPORT_DB,
        "SELECT substr(value, 1, ?) FROM published WHERE dataset=? AND item=?",
        (cfg.tools.READ_RESULT_CHARS, dataset, item),
    )
    return rows[0][0] if rows else "No result"


class ReadService:
    """Resolve every call against the current catalog, including cached MCP tools."""

    def __init__(self, registry: grpc.aio.Channel):
        self.resolve = client(registry, "Registry/Resolve")
        self.timeout = get_settings().tools.RESOLVE_TIMEOUT

    async def lookup(self, request: Struct, context: grpc.aio.ServicerContext) -> Struct:
        try:
            if set(request) != {"name", "item"}:
                raise ValueError("Expected a tool name and item")
            item = validate_item(request["item"])
            tool = await self.resolve(message(name=request["name"]), timeout=self.timeout)
            value = await asyncio.to_thread(fetch_value, tool["dataset"], item)
            return message(value=value)
        except Exception:
            # Keep database paths, query details and upstream errors private.
            await context.abort(grpc.StatusCode.PERMISSION_DENIED, "Read denied")


async def main() -> None:
    async with channel("Registry") as registry:
        service = ReadService(registry)
        await serve("Reads", {"Call": service.lookup})
