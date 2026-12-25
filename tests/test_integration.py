import asyncio
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from rpc import serve
from runtime.sandbox import service as sandbox
from runtime.sandbox.lifecycle import config
from runtime.tools.client import bridge
from tests.go_registry import go_registry
from tests.provider import provider


class Phase(unittest.IsolatedAsyncioTestCase):
    def test_config(self):
        vm = config("vmlinux", "image")
        self.assertTrue(vm["drives"][0]["is_read_only"])
        self.assertNotIn("network-interfaces", vm)
        self.assertEqual(vm["vsock"]["uds_path"], "guest.sock")

    async def check_cli(self, env, *args):
        process = await asyncio.create_subprocess_exec(
            os.environ.get("AGENT_TEST_PYTHON", sys.executable),
            *args,
            cwd=os.environ["AGENT_TEST_ROOT"],
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, errors = await asyncio.wait_for(process.communicate(b"test"), timeout=20)
            self.assertEqual(process.returncode, 0, errors.decode())
            self.assertEqual(
                json.loads(json.loads(output)), {"status": 0, "output": "3\n", "truncated": False}
            )
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def test_live(self):
        """Keep a session open across SQL changes."""
        await self.exercise_services()

    @unittest.skipUnless(
        os.getenv("AGENT_TEST_ROOT") and os.getenv("REGISTRY_TEST_ROOT"),
        "Set AGENT_TEST_ROOT, REGISTRY_TEST_ROOT and TEST_DATABASE_URL for cross-service tests",
    )
    async def test_go_registry_and_agent(self):
        """Resolve a published config by system and agent ID through the real Go registry."""
        folder = self.enterContext(tempfile.TemporaryDirectory())
        registry_socket = await self.enterAsyncContext(go_registry(folder))
        await self.exercise_services(
            registry_socket, live_vm=os.getenv("RUN_FIRECRACKER_SMOKE") == "1"
        )

    async def exercise_services(self, registry_socket=None, *, live_vm=False):
        self.addCleanup(os.umask, os.umask(0o077))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        keys = ("SANDBOX", "READ", "REGISTRY")
        env = {k + "_SOCKET": folder + "/" + k for k in keys}
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}/mcp"
        sockets = list(env.values())
        env.update(MCP_TOKEN=secrets.token_urlsafe(32), MCP_PORT=str(port))

        @asynccontextmanager
        async def connect():
            headers = {"Authorization": "Bearer " + env["MCP_TOKEN"]}
            async with (
                httpx.AsyncClient(headers=headers, trust_env=False) as http,
                streamable_http_client(url, http_client=http) as (reader, writer, _),
                ClientSession(reader, writer) as client,
            ):
                await client.initialize()
                yield client

        self.enterContext(patch.dict(os.environ, env))
        for name, script in [("catalog", "registry"), ("published", "demo")]:
            db = sqlite3.connect(folder + "/" + name + ".db")
            db.executescript(Path(script + ".sql").read_text())
            db.close()

        released = asyncio.Event()

        real_machine = sandbox.machine

        @asynccontextmanager
        async def observed_machine():
            if live_vm:
                async with real_machine() as path:
                    yield path
                self.assertFalse(Path(path).parent.exists())
            else:
                yield "private-guest"
            released.set()

        async def fake_invoke(path, name, args):
            self.assertEqual(
                (path, name, args), ("private-guest", "run_python", {"code": "print(3)"})
            )
            return json.dumps({"status": 0, "output": "3\n", "truncated": False})

        self.enterContext(patch.object(sandbox, "machine", observed_machine))
        if not live_vm:
            self.enterContext(patch.object(sandbox.microvm, "invoke", fake_invoke))
        tasks = [
            asyncio.create_task(serve("Sandbox", {"Session": sandbox.session}, streaming=True)),
        ]
        processes = []
        try:
            for script, args in [
                ("registry", []),
                ("reads", []),
                ("mcp_server", []),
            ]:
                processes.append(
                    subprocess.Popen(
                        [sys.executable, str(Path(script + ".py").resolve()), *args],
                        cwd=folder,
                        env=env,
                    )
                )
            async with asyncio.timeout(15):
                while not all(Path(path).exists() for path in sockets):
                    await asyncio.sleep(0.05)
            async with httpx.AsyncClient(trust_env=False) as http:
                async with asyncio.timeout(10):
                    while True:
                        try:
                            self.assertEqual((await http.post(url)).status_code, 401)
                            break
                        except httpx.ConnectError:
                            await asyncio.sleep(0.05)
            # An independent client can use the service before the agent even exists.
            async with connect() as direct:
                names = [tool.name for tool in (await direct.list_tools()).tools]
                self.assertCountEqual(names, ["run_shell", "run_python", "read_get_service_health"])
                health = await direct.call_tool("read_get_service_health", {"item": "checkout"})
                self.assertEqual(health.content[0].text, "healthy")
            self.assertFalse(released.is_set())
            async with bridge() as session:
                names = [t.name for t in (await session.list_tools()).tools]
                self.assertCountEqual(names, ["run_shell", "run_python", "read_get_service_health"])
                db = sqlite3.connect(folder + "/catalog.db")
                db.execute(
                    "INSERT INTO tools(name,description,dataset) VALUES ('error_count','Errors','errors')"
                )
                db.commit()
                self.assertIn(
                    "read_error_count", [t.name for t in (await session.list_tools()).tools]
                )
                async with connect() as client:
                    result = await client.call_tool("read_error_count", {"item": "checkout"})
                    self.assertEqual(result.content[0].text, "3")
                    result = await client.call_tool("run_python", {"code": "print(3)"})
                    self.assertEqual(
                        json.loads(result.content[0].text),
                        {"status": 0, "output": "3\n", "truncated": False},
                    )
                await asyncio.wait_for(released.wait(), 5)
                if registry_socket:
                    servers = Path(folder) / "servers.yaml"
                    servers.write_text(
                        json.dumps(
                            {
                                "servers": [
                                    dict(
                                        name="workspace",
                                        url=url,
                                        token_env="MCP_TOKEN",
                                        prefix="",
                                        allow=["*"],
                                    )
                                ]
                            }
                        )
                    )
                    agent_env = dict(
                        MCP_TOKEN=env["MCP_TOKEN"],
                        MCP_SERVERS_FILE=str(servers),
                        AGENT_REGISTRY_SOCKET=registry_socket,
                        AGENT_SOCKET=folder + "/agent",
                        MODEL_SOCKET=folder + "/model",
                    )
                    endpoint, requests = self.enterContext(provider())
                    model_env = dict(
                        MODEL_SOCKET=agent_env["MODEL_SOCKET"],
                        AGENT_REGISTRY_SOCKET=registry_socket,
                        MODEL_ENV_FILE=os.devnull,
                        ENABLE_DEFAULT_PROVIDER="false",
                        MODEL_PROVIDERS=json.dumps(
                            [dict(name="fixture", base_url=endpoint, api_key_env="FIXTURE_KEY")]
                        ),
                        FIXTURE_KEY="fixture-only",
                    )
                    processes.append(
                        subprocess.Popen(
                            [os.environ.get("AGENT_TEST_PYTHON", sys.executable), "model.py"],
                            cwd=os.environ["AGENT_TEST_ROOT"],
                            env=model_env,
                        )
                    )
                    async with asyncio.timeout(15):
                        while not Path(model_env["MODEL_SOCKET"]).exists():
                            await asyncio.sleep(0.05)
                    processes.append(
                        subprocess.Popen(
                            [
                                os.environ.get("AGENT_TEST_PYTHON", sys.executable),
                                "phase1.py",
                                "--serve",
                            ],
                            cwd=os.environ["AGENT_TEST_ROOT"],
                            env=agent_env,
                        )
                    )
                    async with asyncio.timeout(15):
                        while not Path(agent_env["AGENT_SOCKET"]).exists():
                            await asyncio.sleep(0.05)
                    for args in [
                        ("-m", "runtime", "--system", "billing"),
                        ("phase1.py", "--agent-id", "ops"),
                    ]:
                        released.clear()
                        requests.clear()
                        await self.check_cli(agent_env, *args)
                        self.assertEqual(len(requests), 3)
                        for request in requests:
                            self.assertEqual(request["model"], "test-model")
                            self.assertEqual(request["temperature"], 0)
                            self.assertEqual(request["messages"][0]["content"], "Pinned config")
                        for request in requests[:2]:
                            self.assertCountEqual(
                                [t["function"]["name"] for t in request["tools"]],
                                ["run_python", "read_error_count"],
                            )
                        self.assertEqual(requests[1]["messages"][-1]["content"], "3")
                        self.assertNotIn("tools", requests[2])
                        await asyncio.wait_for(released.wait(), 5)
                db.execute("UPDATE tools SET enabled=0 WHERE name='error_count'")
                db.commit()
                db.close()
                self.assertTrue(
                    (await session.call_tool("read_error_count", {"item": "checkout"})).isError
                )
                self.assertTrue(
                    (
                        await session.call_tool("read_get_service_health", {"item": "x' OR 1=1"})
                    ).isError
                )
        finally:
            for proc in processes:
                proc.terminate()
                proc.wait(timeout=5)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_cleanup_on_failure(self):
        from unittest.mock import AsyncMock, Mock

        from runtime.sandbox import lifecycle

        proc = Mock(pid=42, returncode=None, wait=AsyncMock())
        spawn = AsyncMock(return_value=proc)
        with (
            patch.dict(os.environ, FC_KERNEL="guest.py", FC_IMAGE="image/init"),
            patch.object(lifecycle.os, "geteuid", return_value=1000),
            patch.object(lifecycle.os, "killpg") as terminate,
            patch.object(lifecycle.os, "access", return_value=True),
            patch.object(lifecycle.shutil, "which", return_value="/bin/firecracker"),
            patch.object(lifecycle.asyncio, "create_subprocess_exec", spawn),
            patch.object(
                lifecycle.microvm, "invoke", AsyncMock(return_value='{"status":0,"output":"ready"}')
            ),
        ):
            paths = []
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "test abort"):
                    async with lifecycle.machine() as sock:
                        paths.append(sock)
                        self.assertTrue((Path(sock).parent / "vm.json").is_file())
                        raise RuntimeError("test abort")
                self.assertFalse(Path(sock).parent.exists())
            self.assertNotEqual(*paths)
            self.assertEqual(terminate.call_count, 2)
            terminate.assert_called_with(42, signal.SIGTERM)
            self.assertEqual(proc.wait.await_count, 2)
            self.assertEqual(spawn.await_count, 2)
