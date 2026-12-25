import os
import re
from pathlib import Path

ROOT = Path("/work")
LIMIT = 16384


def validate(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,95}", name):
        raise ValueError("Expected a simple filename")


def list_files() -> list[str]:
    """List files in this task."""
    return sorted(p.name for p in ROOT.iterdir())


def read_file(name: str) -> str:
    """Read a UTF-8 file in this task."""
    validate(name)
    fd = os.open(ROOT / name, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("File too large")
    return data.decode()


def write_file(name: str, content: str) -> str:
    """Create or replace a UTF-8 file in this task, up to 16 KiB."""
    validate(name)
    data = content.encode()
    if len(data) > LIMIT:
        raise ValueError("File too large")
    if name not in list_files() and len(list_files()) >= 32:
        raise ValueError("File quota reached")
    fd = os.open(ROOT / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    return "Saved"
