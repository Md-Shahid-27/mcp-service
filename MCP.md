# Connect MCP clients

The workspace MCP server runs independently of LangGraph and the model provider. Claude Code, Codex and the agent can use the same Streamable HTTP URL, registry, lookup policies and sandbox commands. Each client controls its own approvals, model behavior, tool caching and session lifetime.

## Run the workspace tools without an agent

Install [the dependencies](README.md#setup). From the mcp-service directory, initialize the synthetic data once.

```sh
umask 077
mkdir -p run
chmod 700 run
sqlite3 catalog.db < registry.sql
sqlite3 published.db < demo.sql
```

Start `.venv/bin/python registry.py` and `.venv/bin/python reads.py` in separate terminals in this directory. Start `.venv/bin/python sandbox.py` on a [prepared KVM worker](README.md#build-a-guest-image-once) for Python and shell commands. Discovery and read tools work without KVM.

Create one random token and provide the same value to the MCP process and trusted clients. For a temporary local demo, start the following commands in one shell. Child processes inherit the token. In a persistent deployment, use a secret manager. The MCP process never needs model credentials.

```sh
export MCP_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
.venv/bin/python mcp_server.py &
```

Use `http://127.0.0.1:8765/mcp`. The endpoint requires a bearer token and accepts local connections only. Changing MCP_PORT requires updating each client URL. No agent, model process or model key is required. Each token holder has the same permissions, including guest execution. Keep this development service off public networks.

## Codex

Run this in the shell with MCP_TOKEN set. Ensure the actual Codex process also inherits that variable. If using an already running editor, restart it from the configured environment.

```sh
codex mcp add workspace --url http://127.0.0.1:8765/mcp --bearer-token-env-var MCP_TOKEN
```

Alternatively merge [the TOML example](examples/codex.toml) into the relevant Codex configuration. See [Codex MCP](https://developers.openai.com/codex/mcp/).

## Claude Code

Merge the workspace entry in [the example](examples/claude.mcp.json) into the project's `.mcp.json`. Launch Claude Code with MCP_TOKEN in the process environment. Approve the project server and inspect it with `/mcp`. The example uses [Claude Code environment expansion](https://code.claude.com/docs/en/mcp). This setup targets a local Claude Code client. A hosted connector cannot reach the loopback URL.

## Verify behavior

Ask each client to call `read_get_service_health` with `{"item":"checkout"}`. The demo returns `healthy`. When KVM is available, call `run_python` with `{"code":"print(6 * 7)"}`. Within the same MCP session, `run_shell` and `run_python` share /work. The first command starts a private guest. Ending the connection or hitting the guest deadline destroys its state. Reconnect for a fresh guest after expiry. Idle MCP sessions expire separately.

The HTTP server supports POST and DELETE. Clients refresh tool listings through tools/list. Reconnect clients that cache a catalog after SQL updates. Registry authorization is checked on each read invocation. The optional local stdio command `.venv/bin/python bridge.py` uses the same handlers with local socket permissions and no HTTP token. Run it from this directory or set absolute socket paths.

## Other clients

Connect to the same endpoint using Streamable HTTP and an Authorization header carrying the bearer token. To use the independent agent-service, set its MCP_TOKEN environment variable to the same secret. It reads the endpoint from its own mcp_servers.yaml.
