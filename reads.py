"""Launch the read-only tool service."""

import asyncio

from runtime.tools.reads import main

if __name__ == "__main__":
    asyncio.run(main())
