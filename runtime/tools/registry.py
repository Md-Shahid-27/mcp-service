"""Registry gRPC service. Re-read the catalog for discovery and each invocation."""

import asyncio
from typing import NamedTuple

import grpc
from google.protobuf.struct_pb2 import Struct

from runtime.guardrails import validate_tool
from runtime.transport.grpc_local import message, serve
from settings import get_settings

from .readonly import query


class RegisteredTool(NamedTuple):
    description: str
    dataset: str


def catalog_rows() -> dict[str, RegisteredTool]:
    cfg = get_settings()
    rows = query(
        cfg.services.CATALOG,
        "SELECT name, description, dataset FROM tools WHERE enabled=1 ORDER BY name LIMIT ?",
        (cfg.tools.TOOL_LIMIT + 1,),
    )
    if len(rows) > cfg.tools.TOOL_LIMIT:
        raise ValueError("Too many enabled tools")

    catalog = {}
    for name, description, dataset in rows:
        validate_tool(name, description)
        catalog[name] = RegisteredTool(description, dataset)
    return catalog


async def listing(req: Struct, ctx: grpc.aio.ServicerContext) -> Struct:
    """Expose metadata to MCP without publishing dataset identifiers."""
    catalog = await asyncio.to_thread(catalog_rows)
    return message(
        tools=[{"name": name, "description": tool.description} for name, tool in catalog.items()]
    )


async def resolve(req: Struct, ctx: grpc.aio.ServicerContext) -> Struct:
    """Recheck enabled status before returning a private dataset identifier."""
    if set(req) != {"name"} or not isinstance(req["name"], str):
        await ctx.abort(grpc.StatusCode.PERMISSION_DENIED, "Unknown tool")

    catalog = await asyncio.to_thread(catalog_rows)
    tool = catalog.get(req["name"])
    if tool is None:
        await ctx.abort(grpc.StatusCode.PERMISSION_DENIED, "Unknown tool")
    return message(dataset=tool.dataset)


async def main() -> None:
    await serve("Registry", {"List": listing, "Resolve": resolve})
