"""Emit bounded lifecycle events without guest payloads or exception details."""

import json
import logging
import time
import uuid
from dataclasses import dataclass, field

logger = logging.getLogger("mcp.sandbox")


@dataclass
class SessionMetrics:
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started: float = field(default_factory=time.monotonic)
    commands: int = 0

    def emit(self, event: str) -> None:
        logger.info(
            json.dumps(
                {
                    "event": event,
                    "session_id": self.session_id,
                    "elapsed_ms": int((time.monotonic() - self.started) * 1000),
                    "commands": self.commands,
                },
                separators=(",", ":"),
            )
        )
