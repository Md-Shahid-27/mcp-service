"""Start a fresh Firecracker process per session on a dedicated KVM worker."""

import asyncio
import json
import os
import shutil
import signal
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
    if not kernel.is_file() or not image.is_file() or kernel.samefile(image):
        raise ValueError("Expected separate kernel and root filesystem files")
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
                probe = json.loads(reply)
                if probe.get("status") == 0 and probe.get("output") == "ready":
                    return
            except (OSError, asyncio.IncompleteReadError):
                # The VSOCK listener may still be starting.
                pass
            await asyncio.sleep(0.1)
        raise RuntimeError("Firecracker exited during boot")


async def _reap(process: asyncio.subprocess.Process) -> None:
    """Signal the entire private timeout/Firecracker group, then wait for the wrapper."""
    if process.returncode is None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            async with asyncio.timeout(3):
                await process.wait()
            return
        except TimeoutError:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


async def _finish(task: asyncio.Task) -> None:
    """Delay caller cancellation until the owned subprocess is accounted for."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


@asynccontextmanager
async def machine() -> AsyncIterator[str]:
    """Own the launch task even if the caller disconnects while spawning."""
    with tempfile.TemporaryDirectory(prefix="agent-") as folder:
        directory = Path(folder)
        socket = str(directory / SOCKET_FILE)
        launch = asyncio.create_task(_launch(directory))
        try:
            await _finish(launch)
            await _wait_for_guest(launch.result(), socket)
            yield socket
        finally:
            if not launch.cancelled() and launch.exception() is None:
                await _finish(asyncio.create_task(_reap(launch.result())))


async def smoke() -> None:
    """Check shared files within a session and a clean workspace between sessions."""
    probes = [
        ("run_shell", "test ! -e probe && echo 42 > probe"),
        (
            "run_python",
            "import os, socket\n"
            "assert os.getuid() == 10001 and os.getcwd() == '/work'\n"
            "assert os.statvfs('/').f_flag & os.ST_RDONLY\n"
            "assert all(name == 'lo' for _, name in socket.if_nameindex())\n"
            'assert int(open("probe").read()) == 42',
        ),
    ]
    for _ in range(2):
        async with asyncio.timeout(get_settings().sandbox.SESSION_TIMEOUT), machine() as socket:
            for name, code in probes:
                reply = await microvm.invoke(socket, name, {"code": code})
                if json.loads(reply).get("status") != 0:
                    raise RuntimeError("VM isolation smoke test failed")
        if Path(socket).parent.exists():
            raise RuntimeError("VM session directory leaked")
    print("Two VM sessions passed")
