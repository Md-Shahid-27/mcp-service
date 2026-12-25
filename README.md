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

With an agent checkout and its own Python environment available, set AGENT_TEST_ROOT to its absolute path and AGENT_TEST_PYTHON to its environment's Python executable. Run `.venv/bin/python -m unittest tests.test_integration` to exercise both agent CLI clients against this service. The test uses a fake model and guest.

The root Dockerfile, server.py and storage.py build the legacy file-only MCP image with `docker build -t scratch-mcp:local .`. The Firecracker build uses image/Dockerfile.

## API boundaries

The [gRPC contract](reads.proto) defines phase.Registry, phase.Reads and phase.Sandbox. The MCP bridge remains compatible with Claude Code and Codex over HTTP or stdio. This registry maps tool names to datasets. The separate [agent registry](https://github.com/Md-Shahid-27/agent-registry) manages agent versions and system selections. It does not grant MCP clients direct access to agent configuration.

| RPC | Request | Result |
|---|---|---|
| Registry/List | Empty Struct | Enabled tool names and descriptions |
| Registry/Resolve | name | Internal dataset identifier |
| Reads/Call | name and item | Published value |
| Sandbox/Session | Bidirectional stream of name and code | Initial ready flag, then one output per request |

For the three-repository integration test, also set REGISTRY_TEST_ROOT to the agent-registry checkout and REGISTRY_TEST_PYTHON to a compatible interpreter. The test starts the registry, creates and publishes an agent, selects it for a system, appends an unpublished draft and verifies both CLI selection paths. All temporary databases and sockets live in a private test directory.
