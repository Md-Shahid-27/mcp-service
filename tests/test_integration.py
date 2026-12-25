import asyncio
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import grpc
import httpx
from google.protobuf.struct_pb2 import Struct
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from rpc import message, serve
from runtime.sandbox import service as sandbox
from runtime.sandbox.lifecycle import config
from runtime.tools.client import bridge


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
            self.assertEqual(json.loads(output), "guest output")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def test_live(self):
        """Keep a session open across SQL changes and exercise both CLI clients."""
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

        @asynccontextmanager
        async def fake_machine():
            try:
                yield "private-guest"
            finally:
                released.set()

        async def fake_invoke(path, name, args):
            self.assertEqual(
                (path, name, args), ("private-guest", "run_python", {"code": "print(3)"})
            )
            return "guest output"

        async def complete(req, ctx):
            tools = json.loads(req["tools"])
            self.assertIn("read_error_count", [t["function"]["name"] for t in tools])
            history = json.loads(req["messages"])
            self.assertEqual(history[0]["content"], "Pinned config")
            self.assertEqual(req["agent_id"], "ops")
            self.assertEqual(req["version"], 1)
            self.assertCountEqual(
                [t["function"]["name"] for t in tools], ["run_python", "read_error_count"]
            )
            if len(history) == 2:
                name, args = "read_error_count", dict(item="checkout")
            elif len(history) == 4:
                self.assertEqual(history[-1]["content"], "3")
                name, args = "run_python", dict(code="print(3)")
            else:
                return message(reply=json.dumps(dict(content=history[-1]["content"])))
            call = dict(
                id=str(len(history)),
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            )
            return message(reply=json.dumps(dict(tool_calls=[call])))

        self.enterContext(patch.object(sandbox, "machine", fake_machine))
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
                    self.assertEqual(result.content[0].text, "guest output")
                await asyncio.wait_for(released.wait(), 5)
                if os.getenv("AGENT_TEST_ROOT") and os.getenv("REGISTRY_TEST_ROOT"):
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
                        AGENT_SOCKET=folder + "/agent",
                        MODEL_SOCKET=folder + "/model",
                    )
                    registry_root = os.getenv("REGISTRY_TEST_ROOT")
                    if registry_root:
                        agent_env["AGENT_REGISTRY_SOCKET"] = folder + "/agent-registry"
                        registry_env = {
                            "AGENT_REGISTRY_SOCKET": agent_env["AGENT_REGISTRY_SOCKET"],
                            "AGENT_REGISTRY_DB": folder + "/agents.db",
                        }
                        python = os.getenv("REGISTRY_TEST_PYTHON", sys.executable)
                        processes.append(
                            subprocess.Popen(
                                [python, "-m", "registry.server"],
                                cwd=registry_root,
                                env=registry_env,
                            )
                        )
                        async with asyncio.timeout(10):
                            while not Path(registry_env["AGENT_REGISTRY_SOCKET"]).exists():
                                await asyncio.sleep(0.05)

                        async def manage(method, **body):
                            cli = await asyncio.create_subprocess_exec(
                                python,
                                "-m",
                                "registry.cli",
                                method,
                                cwd=registry_root,
                                env=registry_env,
                                stdin=asyncio.subprocess.PIPE,
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                            )
                            out, err = await cli.communicate(
                                json.dumps(dict(agent_id="ops", **body)).encode()
                            )
                            self.assertEqual(cli.returncode, 0, err.decode())
                            return json.loads(out)

                        await manage(
                            "CreateAgent",
                            config=dict(
                                system_prompt="Pinned config",
                                model="test-model",
                                access=[
                                    dict(
                                        server="workspace", tools=["read_error_count", "run_python"]
                                    )
                                ],
                            ),
                        )
                        await manage("PublishAgent", version=1)
                        await manage("SelectConfig", version=1, system="billing")
                        await manage(
                            "DraftAgent",
                            expected_version=1,
                            config=dict(system_prompt="Unpublished", model="test-model"),
                        )
                    # Model is an external test double, outside the MCP service config.
                    model = grpc.aio.server()
                    handler = grpc.unary_unary_rpc_method_handler(
                        complete,
                        request_deserializer=Struct.FromString,
                        response_serializer=Struct.SerializeToString,
                    )
                    model.add_generic_rpc_handlers(
                        (
                            grpc.method_handlers_generic_handler(
                                "phase.Model", {"Complete": handler}
                            ),
                        )
                    )
                    model.add_insecure_port("unix:" + agent_env["MODEL_SOCKET"])
                    await model.start()
                    self.addAsyncCleanup(model.stop, 0)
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
                    commands = []
                    if registry_root:
                        commands.extend(
                            [
                                ("-m", "runtime", "--system", "billing"),
                                ("phase1.py", "--agent-id", "ops"),
                            ]
                        )
                    for args in commands:
                        released.clear()
                        await self.check_cli(agent_env, *args)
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

        proc = Mock(returncode=None, wait=AsyncMock())
        spawn = AsyncMock(return_value=proc)
        with (
            patch.dict(os.environ, FC_KERNEL="guest.py", FC_IMAGE="guest.py"),
            patch.object(lifecycle.os, "geteuid", return_value=1000),
            patch.object(lifecycle.os, "access", return_value=True),
            patch.object(lifecycle.shutil, "which", return_value="/bin/firecracker"),
            patch.object(lifecycle.asyncio, "create_subprocess_exec", spawn),
            patch.object(lifecycle.microvm, "invoke", AsyncMock(return_value='{"output":"ready"}')),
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
            self.assertEqual(proc.terminate.call_count, 2)
            self.assertEqual(proc.wait.await_count, 2)
            self.assertEqual(spawn.await_count, 2)
