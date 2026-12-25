"""Isolated Go registry fixture for the cross-repository test."""

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit


async def run(*args, cwd, env=None, data=b"", timeout=30):
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(data), timeout)
        if process.returncode:
            raise RuntimeError(f"{Path(args[0]).name} failed: {err.decode()}")
        return out
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@asynccontextmanager
async def database(root):
    """Only use a dedicated test URL. Each run owns exactly one random schema."""
    url = os.getenv("TEST_DATABASE_URL", "")
    parts = urlsplit(url)
    params = parse_qs(parts.query, keep_blank_values=True)
    if not url.startswith(("postgres://", "postgresql://")) or "#" in url:
        raise ValueError("Set TEST_DATABASE_URL to a PostgreSQL test database URL")
    if {"search_path", "options", "password", "service"} & params.keys():
        raise ValueError(
            "Use a plain test URL without search_path, options, password or service parameters"
        )

    # Keep credentials out of psql's command line. pgx reads the original URL.
    cli_env = dict(os.environ)
    cli_url = url
    if parts.password is not None:
        cli_env["PGPASSWORD"] = unquote(parts.password)
        cli_url = url.replace(":" + parts.password + "@", "@", 1)

    async def sql(statement):
        await run(
            "psql",
            "-Xqw",
            "-v",
            "ON_ERROR_STOP=1",
            "-d",
            cli_url,
            data=statement.encode(),
            cwd=root,
            env=cli_env,
        )

    schema = "mcp_test_" + secrets.token_hex(12)
    await sql(f"CREATE SCHEMA {schema};")
    try:
        separator = "&" if "?" in url else "?"
        dsn = f"{url}{separator}search_path={schema}"
        await run("make", "migrate", cwd=root, env=dict(os.environ, DATABASE_URL=dsn), timeout=180)
        yield dsn
    finally:
        await sql(f"DROP SCHEMA {schema} CASCADE;")


@asynccontextmanager
async def go_registry(folder):
    root = Path(os.environ["REGISTRY_TEST_ROOT"]).resolve()
    await run(
        "go",
        "build",
        "-mod=readonly",
        "-o",
        folder + "/",
        "./cmd/registry",
        "./cmd/registryctl",
        cwd=root,
        timeout=180,
    )
    socket = Path(folder) / "agent-registry"
    client = {"AGENT_REGISTRY_SOCKET": str(socket)}

    async def manage(method, **body):
        data = json.dumps(dict(agent_id="ops", **body)).encode()
        result = await run(
            "./registryctl",
            method,
            cwd=folder,
            env=client,
            data=data,
            timeout=10,
        )
        return json.loads(result)

    async with database(root) as dsn:
        env = {k: v for k, v in os.environ.items() if k.startswith("PG") or k == "HOME"}
        env.update(client, DATABASE_URL=dsn, AGENT_MODELS="test-model")
        server = await asyncio.create_subprocess_exec("./registry", cwd=folder, env=env)
        try:
            async with asyncio.timeout(10):
                while not socket.is_socket():
                    if server.returncode is not None:
                        raise RuntimeError(f"Go registry exited with status {server.returncode}")
                    await asyncio.sleep(0.05)
            await manage(
                "CreateAgent",
                config=dict(
                    system_prompt="Pinned config",
                    model="test-model",
                    provider="fixture",
                    max_tool_calls=2,
                    temperature=0,
                    access=[dict(server="workspace", tools=["read_error_count", "run_python"])],
                ),
            )
            await manage("PublishAgent", version=1)
            await manage("SelectConfig", version=1, system="billing")
            await manage(
                "DraftAgent",
                expected_version=1,
                config=dict(system_prompt="Unpublished", model="test-model"),
            )
            yield str(socket)
        finally:
            if server.returncode is None:
                server.terminate()
                try:
                    await asyncio.wait_for(server.wait(), 8)
                except TimeoutError:
                    server.kill()
                    await server.wait()
