"""Compatibility exports for the local transport."""

from runtime.transport.grpc_local import channel, client, message, serve, socket_path

__all__ = ["channel", "client", "message", "serve", "socket_path"]
