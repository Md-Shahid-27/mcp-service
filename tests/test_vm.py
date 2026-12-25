import asyncio
import json
import tempfile
import unittest

from runtime.sandbox import vsock as microvm


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch(self):
        seen = []

        async def guest(reader, writer):
            seen.append(await reader.readline())
            writer.write(b"OK 1234\n")
            seen.append(json.loads(await reader.readline()))
            writer.write(b'{"status":0}\n')
            writer.close()

        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/vsock"
            async with await asyncio.start_unix_server(guest, path):
                for kind in ("python", "shell"):
                    result = await microvm.invoke(path, "run_" + kind, {"code": "sample"})
                    self.assertEqual(json.loads(result)["status"], 0)
                    self.assertEqual(
                        seen[-2:],
                        [
                            b"CONNECT 5000\n",
                            dict(kind=kind, code="sample", timeout=8, output_bytes=8192),
                        ],
                    )

    async def test_denied(self):
        for name, args in [
            ("prod_sql", {}),
            ("run_shell", {"code": "x", "path": "x"}),
            ("run_python", {"code": "a" * 16385}),
        ]:
            with self.assertRaises(ValueError):
                await microvm.invoke("/missing", name, args)
        with self.assertRaises(FileNotFoundError):
            await microvm.invoke("/missing/socket", "run_shell", {"code": "x"})
