"""Loopback-only, single-trust-domain MCP endpoint."""

import os
import secrets
from contextlib import asynccontextmanager

import uvicorn
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from settings import get_settings

from .bridge import create_server


class AuthenticatedEndpoint:
    def __init__(self, manager, token: str):
        self.manager = manager
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope)
        provided = headers.get("authorization", "").encode()
        if not secrets.compare_digest(provided, self.expected):
            response = PlainTextResponse(
                "Unauthorized", 401, headers={"WWW-Authenticate": "Bearer"}
            )
            await response(scope, receive, send)
            return
        await self.manager.handle_request(scope, receive, send)


def create_app():
    token = os.environ.get("MCP_TOKEN", "").strip()
    if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("Set MCP_TOKEN to a random token of at least 32 ASCII characters")
    cfg = get_settings().mcp
    hosts = [f"{host}:{cfg.MCP_PORT}" for host in ("127.0.0.1", "localhost")]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{host}" for host in hosts],
    )
    manager = StreamableHTTPSessionManager(
        create_server(),
        security_settings=security,
        session_idle_timeout=cfg.MCP_IDLE_SECONDS,
        max_sessions=cfg.MCP_SESSION_LIMIT,
        max_request_body_size=1048576,
    )

    @asynccontextmanager
    async def lifespan(_app):
        async with manager.run():
            yield

    endpoint = AuthenticatedEndpoint(manager, token)
    route = Route("/mcp", endpoint, methods=["POST", "DELETE"])
    return Starlette(routes=[route], lifespan=lifespan)


def main():
    uvicorn.run(
        create_app(),
        host="127.0.0.1",
        port=get_settings().mcp.MCP_PORT,
        proxy_headers=False,
        access_log=False,
    )
