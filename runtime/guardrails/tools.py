"""Input policy for the sandbox, read service and tool registry."""

import re

from settings import get_settings

# Leave room for the read_ namespace when publishing a registry entry.
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{0,55}")
SANDBOX_TOOLS = ("run_shell", "run_python")


def validate_tool(name: str, description: str) -> None:
    """Validate a read tool before exposing it in the catalog."""
    if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
        raise ValueError("Invalid registry tool name")
    max_chars = get_settings().tools.TOOL_DESCRIPTION_CHARS
    if not isinstance(description, str) or len(description) > max_chars:
        raise ValueError("Invalid tool description")


def validate_item(item: object) -> str:
    """Require a single lookup key matching the published MCP schema."""
    if not isinstance(item, str) or not re.fullmatch(get_settings().tools.item_pattern, item):
        raise ValueError("Invalid item key")
    return item


def validate_code(name: str, args: dict) -> str:
    """Check the guest operation and UTF-8 payload size before opening VSOCK."""
    if name not in SANDBOX_TOOLS or not isinstance(args, dict) or set(args) != {"code"}:
        raise ValueError("Invalid execution request")
    code = args["code"]
    if (
        not isinstance(code, str)
        or len(code.encode("utf-8")) > get_settings().sandbox.COMMAND_MAX_BYTES
    ):
        raise ValueError("Invalid code")
    return code
