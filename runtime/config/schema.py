"""Types and constraints for each section of config.yaml."""

from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1)]
Seconds = Annotated[int, Field(ge=1, le=3600)]


class Section(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        hide_input_in_errors=True,
        allow_inf_nan=False,
    )


class Services(Section):
    REGISTRY_SOCKET: Text
    READ_SOCKET: Text
    SANDBOX_SOCKET: Text
    CATALOG: Text
    EXPORT_DB: Text


class Sandbox(Section):
    SESSION_TIMEOUT: Seconds
    FC_KERNEL: str
    FC_IMAGE: str
    FC_VCPUS: int = Field(ge=1, le=32)
    FC_MEMORY_MIB: int = Field(ge=1, le=32768)
    FC_BOOT_TIMEOUT: Seconds
    COMMAND_TIMEOUT: int = Field(ge=1, le=60)
    COMMAND_MAX_BYTES: int = Field(ge=1, le=16384)
    COMMAND_OUTPUT_BYTES: int = Field(ge=1, le=8192)
    SANDBOX_CONCURRENCY: int = Field(ge=1, le=128)


class Tools(Section):
    TOOL_LIMIT: int = Field(ge=1, le=126)
    TOOL_DESCRIPTION_CHARS: int = Field(ge=1, le=2048)
    READ_RESULT_CHARS: int = Field(ge=1, le=65536)
    READ_ITEM_CHARS: int = Field(ge=1, le=256)
    SQLITE_TIMEOUT: float = Field(gt=0, le=60)
    DISCOVERY_TIMEOUT: Seconds
    LOOKUP_TIMEOUT: Seconds
    RESOLVE_TIMEOUT: Seconds

    @property
    def item_pattern(self):
        return rf"^[A-Za-z0-9_.-]{{1,{self.READ_ITEM_CHARS}}}$"


class Rpc(Section):
    RPC_CONCURRENCY: int = Field(ge=1, le=1024)
    RPC_MAX_BYTES: int = Field(ge=1024, le=16777216)
    RPC_GRACE_SECONDS: Seconds


class Mcp(Section):
    MCP_PORT: int = Field(ge=1024, le=65535)
    MCP_IDLE_SECONDS: Seconds
    MCP_SESSION_LIMIT: int = Field(ge=1, le=256)


class Settings(Section):
    mcp: Mcp
    services: Services
    sandbox: Sandbox
    tools: Tools
    rpc: Rpc

    @property
    def session_deadline(self) -> int:
        """Allow the server time to clean up after the agent timeout."""
        return self.sandbox.SESSION_TIMEOUT + self.rpc.RPC_GRACE_SECONDS

    @model_validator(mode="after")
    def validate_limits(self):
        if self.tools.RESOLVE_TIMEOUT >= self.tools.LOOKUP_TIMEOUT:
            raise ValueError("RESOLVE_TIMEOUT must be below LOOKUP_TIMEOUT")
        sockets = [
            Path(v).resolve()
            for k, v in self.services.model_dump().items()
            if k.endswith("_SOCKET")
        ]
        if len(set(sockets)) != len(sockets):
            raise ValueError("Each service needs a distinct socket")
        return self
