# Workspace MCP service

Standalone MCP tools for Claude Code, Codex and other clients. This repository owns tool discovery, read-only SQLite lookups, and Python and shell execution in a Firecracker guest. No agent checkout, model provider or API key is required.

## Setup

Run from this directory on Linux with Python 3.12 and sqlite3. Tests use temporary loopback and Unix sockets.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python settings.py
.venv/bin/python -m unittest -v
```

[Start the services and connect clients](MCP.md). For a read-only demo, run the registry, reads and HTTP processes. Launch the sandbox worker for guest commands. Use synthetic data in this prototype.

| Process | Purpose |
|---|---|
| [mcp_server.py](mcp_server.py) | Authenticated Streamable HTTP on 127.0.0.1:8765/mcp |
| [bridge.py](bridge.py) | Alternative stdio transport for trusted local clients |
| [registry.py](registry.py) | Discover and resolve approved tools |
| [reads.py](reads.py) | Read the selected dataset using a bound lookup key |
| [sandbox.py](sandbox.py) | Own a guest per active command session |

[Tool routing](runtime/tools/router.py) shares the same [policies](runtime/guardrails/tools.py) across transports. The [gRPC contracts](reads.proto) are private to this service. Keep the socket directory at mode 0700. The first guest command starts a VM. Reads and discovery require no guest. A session ends on disconnect, expiry or explicit shutdown.

## Configuration

[config.yaml](config.yaml) supplies defaults. Set MCP_CONFIG to an optional YAML override and use matching uppercase process variables for individual values. Only the HTTP process needs MCP_TOKEN. SESSION_TIMEOUT controls guest lifetime independently of the agent budget. Inject credentials through the environment. Do not commit tokens, database files, kernels or images.

## Build a guest image once

On a dedicated Linux x86-64 KVM worker, install Docker BuildKit, Python 3.12 with venv, sqlite3, GNU coreutils and Firecracker. Use a matching verified uncompressed x86-64 vmlinux from your approved Firecracker release or kernel build. Include virtio block, virtio MMIO, virtio-vsock, devtmpfs, tmpfs and ext4 **built in**. See [upstream setup](https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md). Run from this directory.

```sh
docker buildx build --platform linux/amd64 -f image/Dockerfile --output type=local,dest=out .
sha256sum out/rootfs.ext4
export FC_IMAGE="$PWD/out/rootfs.ext4"
export FC_KERNEL=/opt/agent/vmlinux
.venv/bin/python lifecycle.py
```

BuildKit creates a Debian ext4 filesystem without mounting it on the host. The guest contains Python and /bin/sh. Add approved packages in the guest stage, rebuild and deploy a new immutable image version. Pin the base image digest and package versions before release. Keep kernel and image owned by an administrator and read-only to the worker. The kernel is separate from the root disk. lifecycle.py requires a non-root user with /dev/kvm access. Its real smoke test boots two VMs and checks shell-to-Python file sharing and cross-session isolation. Run this before enabling the agent.

### Verify the worker and monitor sessions

On the dedicated non-root KVM worker, set `FC_KERNEL` and `FC_IMAGE` as above. Install the Firecracker executable on the worker's trusted PATH and ensure the service account can access `/dev/kvm`. The same live smoke test can be included explicitly in a worker acceptance run.

```sh
RUN_FIRECRACKER_SMOKE=1 .venv/bin/python -m unittest -v tests.test_lifecycle.Lifecycle.test_live_firecracker
```

The test starts two fresh guests sequentially. It checks the guest UID, working directory, read-only root, absence of interfaces other than loopback, shell-to-Python file sharing, workspace isolation and host session directory removal. The normal test suite skips this real VM test.

The standalone sandbox worker emits JSON events to stderr for each session. Group events by the random `session_id`. The `ready` event's `elapsed_ms` measures time from stream handling to guest readiness. A final `closed`, `failed`, `cancelled` or `timeout` event reports total duration and the number of commands that returned a guest response, including nonzero guest exits. Events omit code, results, socket paths and exception messages. A hard worker crash can leave an unmatched `starting` event.

Use SIGTERM for an orderly worker stop. On session teardown the worker sends SIGTERM to the private process group, waits three seconds and escalates to SIGKILL if needed. A separate GNU timeout bounds guest lifetime even after a worker crash. After a hard crash, verify no process owns the session directory before manually removing stale files.

## Publish or revoke a read tool live

Run in the same working directory with a trusted registry administrator account.

```sh
sqlite3 catalog.db "INSERT INTO tools(name,description,dataset) VALUES ('error_count','Lookup error count by service ID','errors');"
sqlite3 catalog.db "UPDATE tools SET enabled=0 WHERE name='error_count';"
```

Run those separately. After the insert the agent sees read_error_count on its next planning step. The gRPC service checks enabled status again at invocation. Revocation does not cancel in-flight reads. Use stable names and immutable dataset mappings. The registry accepts up to 100 enabled rows with lowercase names and short descriptions. Every read takes one item key. An insert exposes an existing approved dataset, never executable SQL, a URL or a command. New logic or a different parameter contract requires a new backend capability. run_shell and run_python are fixed guest primitives.

The workspace HTTP listener binds exclusively to loopback. This is a single authorization domain. Only publish records that every caller in that domain can read and send to the model and guest. The demo uses read-only SQLite connections and fixed parameterized lookups over a synthetic export. No production access is configured.

## Before production

- Separate OS identities and configure socket access policies. Restrict registry database access to the registry process and read replica access to the reads process. Give only trusted administrators registry write access. Enforce caller identity, tenant and row authorization on every RPC. Use mutually authenticated TLS and explicit service identities for cross-host gRPC. Never expose this local insecure transport over TCP.
- Treat guest and tool results as untrusted. The model can request another read after processing guest output. Use separate workflows or a fixed per-job read scope for sensitive data. Add audit logs, rate limits and explicit output redaction. Do not pass secrets in tasks.
- This development launcher runs Firecracker directly. Use a separate hardened worker with the [Firecracker jailer and host controls](https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md), unique identities, cgroups, watchdog and orphan cleanup before untrusted workloads. Keep kernel and hypervisor patched. Prevent worker access to production. Guest processes may survive an individual command and can corrupt guest results. The VM is the isolation boundary.

## Optional compatibility test

The optional cross-service test requires the agent and Go registry checkouts, Go, Make, `psql` and a dedicated PostgreSQL test database with permission to create schemas. Install the Python dependencies in the MCP and agent checkouts first. From this repository run

```sh
export REGISTRY_TEST_ROOT="$(cd ../agent-registry && pwd)"
export AGENT_TEST_ROOT="$(cd ../agent-service && pwd)"
export AGENT_TEST_PYTHON="$AGENT_TEST_ROOT/.venv/bin/python"
export TEST_DATABASE_URL="postgresql:///agent_registry_test"
.venv/bin/python -m unittest -v tests.test_integration.Phase.test_go_registry_and_agent
```

The test builds Go binaries in a temporary directory, migrates a unique PostgreSQL schema, and starts the registry on a private Unix socket. It publishes a revision, pins it to a system, creates a newer draft and exercises both agent CLI clients through the real model worker. A local Chat Completions fixture checks provider routing and the two-call tool budget. The guest is simulated by default. On the dedicated KVM worker, set `RUN_FIRECRACKER_SMOKE=1` with the image and kernel settings above to use actual VMs for the same cross-service test. Cleanup drops the test schema. The normal MCP-only suite runs without PostgreSQL when the checkout variables are unset.

The root Dockerfile, server.py and storage.py build the legacy file-only MCP image with `docker build -t scratch-mcp:local .`. The Firecracker build uses image/Dockerfile.

## API boundaries

The [gRPC contract](reads.proto) defines phase.Registry, phase.Reads and phase.Sandbox. The MCP bridge remains compatible with Claude Code and Codex over HTTP or stdio. This registry maps tool names to datasets. The separate [agent registry](https://github.com/Md-Shahid-27/agent-registry) manages agent versions and system selections. It does not grant MCP clients direct access to agent configuration.

| RPC | Request | Result |
|---|---|---|
| Registry/List | Empty Struct | Enabled tool names and descriptions |
| Registry/Resolve | name | Internal dataset identifier |
| Reads/Call | name and item | Published value |
| Sandbox/Session | Bidirectional stream of name and code | Initial ready flag, then one output per request |
