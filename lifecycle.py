"""Run the two-session Firecracker smoke test."""

import asyncio

from runtime.sandbox.lifecycle import config, machine, smoke

__all__ = ["config", "machine", "smoke"]

if __name__ == "__main__":
    asyncio.run(smoke())
