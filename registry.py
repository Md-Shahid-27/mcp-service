"""Launch the live tool registry service."""

import asyncio

from runtime.tools.registry import catalog_rows, listing, main, resolve

__all__ = ["catalog_rows", "listing", "main", "resolve"]

if __name__ == "__main__":
    asyncio.run(main())
