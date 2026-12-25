"""Local protobuf contracts over private Unix sockets."""

import os
from pathlib import Path

import grpc
from google.protobuf.struct_pb2 import Struct

from settings import get_settings


def socket_path(service):
    key = "READ" if service == "Reads" else service.upper()
    return str(Path(getattr(get_settings().services, key + "_SOCKET")).resolve())


def channel(service):
    return grpc.aio.insecure_channel(
        "unix:" + socket_path(service), options=[("grpc.enable_retries", 0)]
    )


def message(**data):
    obj = Struct()
    obj.update(data)
    return obj


def client(connection, method, streaming=False):
    factory = connection.stream_stream if streaming else connection.unary_unary
    return factory(
        "/phase." + method,
        request_serializer=Struct.SerializeToString,
        response_deserializer=Struct.FromString,
    )


async def serve(service, methods, streaming=False):
    os.umask(0o077)
    path = Path(socket_path(service))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.stat().st_mode & 0o077:
        raise PermissionError("Use a private socket directory (mode 0700)")
    factory = (
        grpc.stream_stream_rpc_method_handler if streaming else grpc.unary_unary_rpc_method_handler
    )
    handlers = {
        key: factory(
            fn, request_deserializer=Struct.FromString, response_serializer=Struct.SerializeToString
        )
        for key, fn in methods.items()
    }
    cfg = get_settings()
    concurrency = (
        cfg.sandbox.SANDBOX_CONCURRENCY if service == "Sandbox" else cfg.rpc.RPC_CONCURRENCY
    )
    server = grpc.aio.server(
        maximum_concurrent_rpcs=concurrency,
        options=[("grpc.max_receive_message_length", cfg.rpc.RPC_MAX_BYTES)],
    )
    server.add_generic_rpc_handlers(
        (grpc.method_handlers_generic_handler("phase." + service, handlers),)
    )
    server.add_insecure_port("unix:" + str(path))
    await server.start()
    try:
        await server.wait_for_termination()
    finally:
        await server.stop(0)
