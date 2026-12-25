"""Exercise VM ownership without starting a real VM unless explicitly enabled."""

import asyncio
import json
import os
import signal
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, call, patch

import grpc

from runtime.sandbox import lifecycle, service
from runtime.transport.grpc_local import message


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_during_spawn_still_reaps_before_cleanup(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        process = Mock(pid=42, returncode=None, wait=AsyncMock())
        dirs = []

        async def spawn(directory):
            dirs.append(directory)
            entered.set()
            await release.wait()
            return process

        async def start():
            async with lifecycle.machine():
                self.fail("cancelled launch yielded a socket")

        with (
            patch.object(lifecycle, "_launch", spawn),
            patch.object(lifecycle, "_wait_for_guest") as ready,
            patch("os.killpg") as terminate,
        ):
            task = asyncio.create_task(start())
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            await asyncio.sleep(0)
            self.assertTrue(dirs[0].exists())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task

        ready.assert_not_awaited()
        terminate.assert_called_once_with(42, signal.SIGTERM)
        process.wait.assert_awaited_once()
        self.assertFalse(dirs[0].exists())

    async def test_stuck_group_receives_kill_after_grace(self):
        process = Mock(pid=42, returncode=None, wait=AsyncMock(side_effect=[TimeoutError, 0]))
        with patch("os.killpg") as terminate:
            await lifecycle._reap(process)
        self.assertEqual(
            terminate.call_args_list, [call(42, signal.SIGTERM), call(42, signal.SIGKILL)]
        )
        self.assertEqual(process.wait.await_count, 2)

    async def test_boot_error_reaps_without_reusing_socket(self):
        process = Mock(pid=42, returncode=1, wait=AsyncMock())
        with (
            patch.object(lifecycle, "_launch", return_value=process),
            patch("os.killpg") as terminate,
            self.assertRaisesRegex(RuntimeError, "during boot"),
        ):
            async with lifecycle.machine():
                self.fail("unavailable VM yielded a socket")
        terminate.assert_not_called()
        process.wait.assert_awaited_once()

    async def test_events_exclude_guest_data_and_errors(self):
        @asynccontextmanager
        async def machine():
            yield "secret socket"

        async def requests():
            yield message(name="run_shell", code="secret command")
            yield message(name="run_python", code="secret code")

        ctx = Mock(abort=AsyncMock())
        with (
            patch.object(service, "machine", machine),
            patch.object(
                service.microvm,
                "invoke",
                side_effect=["secret reply", TimeoutError("secret error")],
            ),
            self.assertLogs("mcp.sandbox", level="INFO") as logs,
        ):
            output = [item async for item in service.session(requests(), ctx)]
        self.assertEqual(output[-1]["output"], "secret reply")
        ctx.abort.assert_awaited_once_with(
            grpc.StatusCode.DEADLINE_EXCEEDED, "Sandbox deadline exceeded"
        )
        self.assertNotIn("secret", str(logs.output))
        events = [json.loads(record.getMessage()) for record in logs.records]
        self.assertEqual([e["event"] for e in events], ["starting", "ready", "timeout"])
        self.assertEqual(len({e["session_id"] for e in events}), 1)
        self.assertEqual(events[-1]["commands"], 1)

    @unittest.skipUnless(os.getenv("RUN_FIRECRACKER_SMOKE") == "1", "requires dedicated KVM worker")
    async def test_live_firecracker(self):
        await lifecycle.smoke()
