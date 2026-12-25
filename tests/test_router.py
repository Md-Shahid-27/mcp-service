"""Dispatch rules for one MCP session."""

import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

import grpc

from runtime.tools.router import ToolRouter
from runtime.transport.grpc_local import message


class RouterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stream = AsyncMock()
        self.lookup = AsyncMock(return_value=message(value="healthy"))
        reads = Mock()
        reads.unary_unary.return_value = self.lookup
        self.router = ToolRouter(Mock(), reads, self.stream)

    async def test_read_strips_only_the_public_prefix(self):
        result = await self.router.call("read_read_status", {"item": "checkout"})
        self.assertEqual(result, "healthy")
        self.assertEqual(
            dict(self.lookup.await_args.args[0]), {"name": "read_status", "item": "checkout"}
        )
        self.stream.write.assert_not_awaited()

    async def test_invalid_calls_stop_before_dispatch(self):
        for name, args in [
            ("read_status", {"item": "../outside"}),
            ("read_status", {"item": "ok", "dataset": "private"}),
            ("run_python", {"code": "pass", "path": "/tmp"}),
            ("unknown", {"code": "pass"}),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                await self.router.call(name, args)
        self.lookup.assert_not_awaited()
        self.stream.write.assert_not_awaited()

    async def test_commands_do_not_interleave_on_the_same_stream(self):
        events = []

        async def write(req):
            events.append(req["code"])
            await asyncio.sleep(0)

        async def read():
            output = events[-1]
            events.append("reply")
            return message(output=output)

        self.stream.write.side_effect = write
        self.stream.read.side_effect = read
        results = await asyncio.gather(
            self.router.call("run_shell", {"code": "first"}),
            self.router.call("run_python", {"code": "second"}),
        )
        self.assertEqual(results, ["first", "second"])
        self.assertEqual(events, ["first", "reply", "second", "reply"])

    async def test_closed_guest_stream(self):
        self.stream.read.return_value = grpc.aio.EOF
        with self.assertRaisesRegex(ValueError, "Sandbox unavailable"):
            await self.router.call("run_python", {"code": "pass"})
