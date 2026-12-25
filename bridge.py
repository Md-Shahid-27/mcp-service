"""Launch a session's MCP stdio server."""

import asyncio

from runtime.tools.bridge import EXEC, main

__all__ = ["EXEC", "main"]

if __name__ == "__main__":
    asyncio.run(main())
