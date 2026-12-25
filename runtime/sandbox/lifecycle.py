"""Start a fresh Firecracker process per session on a dedicated KVM worker."""

import asyncio
import json
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from settings import get_settings

from . import vsock as microvm

SOCKET_FILE = "guest.sock"
CONFIG_FILE = "vm.json"


def config(kernel: str | Path, image: str | Path) -> dict:
    """Use a read-only disk, no network interfaces and a private VSOCK path."""
    limits = get_settings().sandbox
    return {
        "boot-source": {
            "kernel_image_path": str(kernel),
            "boot_args": "console=ttyS0 reboot=k panic=1 pci=off ro root=/dev/vda init=/agent-init",
        },
        "drives": [
            {
                "drive_id": "rootfs",
                "path_on_host": str(image),
                "is_root_device": True,
                "is_read_only": True,
            }
        ],
        "machine-config": {
            "vcpu_count": limits.FC_VCPUS,
            "mem_size_mib": limits.FC_MEMORY_MIB,
        },
        "vsock": {"guest_cid": 3, "uds_path": SOCKET_FILE},
    }


async def _launch(directory: Path) -> asyncio.subprocess.Process:
    if os.geteuid() == 0:
        raise RuntimeError("Run as an unprivileged KVM worker")
    binary = shutil.which("firecracker")
    if not binary or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise RuntimeError("Firecracker and KVM access required")

    settings = get_settings()
    sandbox = settings.sandbox
    if not sandbox.FC_KERNEL or not sandbox.FC_IMAGE:
        raise ValueError("FC_KERNEL and FC_IMAGE are required")
    kernel = Path(sandbox.FC_KERNEL).resolve(strict=True)
    image = Path(sandbox.FC_IMAGE).resolve(strict=True)
    (directory / CONFIG_FILE).write_text(json.dumps(config(kernel, image)))

    # A separate process deadline covers a worker crash during the session.
    deadline = settings.sandbox.SESSION_TIMEOUT + 15
    return await asyncio.create_subprocess_exec(
        "/usr/bin/timeout",
        "-k",
        "2",
        str(deadline),
        binary,
        "--no-api",
        "--config-file",
        CONFIG_FILE,
        cwd=directory,
        env={},
        start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )


async def _wait_for_guest(process: asyncio.subprocess.Process, socket: str) -> None:
    async with asyncio.timeout(get_settings().sandbox.FC_BOOT_TIMEOUT):
        while process.returncode is None:
            try:
                reply = await microvm.invoke(socket, "run_shell", {"code": "printf ready"})
                if json.loads(reply).get("output") == "ready":
                    return
            except (OSError, asyncio.IncompleteReadError):
                # The VSOCK listener may still be starting.
                pass
            await asyncio.sleep(0.1)
        raise RuntimeError("Firecracker exited during boot")


@asynccontextmanager
async def machine() -> AsyncIterator[str]:
    """Yield a ready socket, then reap the process before removing its files."""
    with tempfile.TemporaryDirectory(prefix="agent-") as folder:
        directory = Path(folder)
        socket = str(directory / SOCKET_FILE)
        process = await _launch(directory)
        try:
            await _wait_for_guest(process, socket)
            yield socket
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
            await process.wait()


async def smoke() -> None:
    """Check shared files within a session and a clean workspace between sessions."""
    probes = [
        ("run_shell", "test ! -e probe && echo 42 > probe"),
        ("run_python", 'assert int(open("probe").read()) == 42'),
    ]
    for _ in range(2):
        async with machine() as socket:
            for name, code in probes:
                reply = await microvm.invoke(socket, name, {"code": code})
                if json.loads(reply).get("status") != 0:
                    raise RuntimeError("VM isolation smoke test failed")
    print("Two VM sessions passed")
