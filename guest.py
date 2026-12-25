"""Install ONLY inside the disposable Firecracker guest."""

import json
import os
import signal
import socket
import subprocess
import tempfile
from pathlib import Path


def execute(request):
    timeout = request.get("timeout", 8)
    limit = request.get("output_bytes", 8192)
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise ValueError()
    if type(limit) is not int or not 1 <= limit <= 8192:
        raise ValueError()
    kind = request["kind"]
    code = request["code"]
    if not isinstance(code, str) or len(code.encode()) > 16384:
        raise ValueError()
    command = {"shell": ["/bin/sh", "-c"], "python": ["/usr/bin/python3", "-c"]}[kind]
    with tempfile.TemporaryFile(dir="/work") as output:
        process = subprocess.Popen(
            command + [code],
            cwd="/work",
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={"PATH": "/usr/bin:/bin", "HOME": "/work", "TMPDIR": "/work"},
        )
        try:
            status = process.wait(timeout=timeout)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        output.seek(0)
        data = output.read(limit + 1)
        return dict(
            status=status, output=data[:limit].decode(errors="replace"), truncated=len(data) > limit
        )


def serve():
    if os.getuid() != 10001 or not Path("/etc/agent-guest").is_file():
        raise SystemExit("Guest image required")
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as listener:
        listener.bind((socket.VMADDR_CID_ANY, 5000))
        listener.listen(1)
        while True:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(12)
                try:
                    with conn.makefile("rb") as stream:
                        line = stream.readline(100000)
                        if not line.endswith(b"\n"):
                            continue
                        reply = execute(json.loads(line))
                except Exception:
                    reply = dict(error="Execution failed or timed out")
                try:
                    conn.sendall(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
                except OSError:
                    pass


if __name__ == "__main__":
    serve()
