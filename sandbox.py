"""Start the sandbox gRPC server."""

import asyncio

from runtime.sandbox.service import machine, main, microvm, session

__all__ = ["machine", "main", "microvm", "session"]

if __name__ == "__main__":
    asyncio.run(main())
