"""Typed server settings. Authentication tokens stay in the environment."""

import os
from functools import lru_cache
from pathlib import Path

import yaml

from runtime.config.schema import Settings

ROOT = Path(__file__).resolve().parent
CONFIG = Path(os.getenv("MCP_CONFIG", ROOT / "config.yaml")).resolve()


@lru_cache
def defaults():
    data = {}
    for path in dict.fromkeys([ROOT / "config.yaml", CONFIG]):
        with path.open(encoding="utf8") as source:
            document = yaml.safe_load(source)
        if not isinstance(document, dict):
            raise ValueError("Expected YAML settings sections")
        for section, values in document.items():
            if section not in Settings.model_fields or not isinstance(values, dict):
                raise ValueError(f"Invalid settings section {section}")
            if "MCP_TOKEN" in values:
                raise ValueError("Keep MCP_TOKEN outside YAML")
            data.setdefault(section, {}).update(values)
    return Settings.model_validate(data)


@lru_cache(maxsize=8)
def _merge(base: Settings, overrides: tuple) -> Settings:
    data = base.model_dump()
    for section, key, value in overrides:
        data[section][key] = value
    return Settings.model_validate(data)


def get_settings() -> Settings:
    base = defaults()
    overrides = tuple(
        (group, key, value)
        for group, section in base
        for key in type(section).model_fields
        if (value := os.getenv(key)) is not None
    )
    return _merge(base, overrides) if overrides else base


if __name__ == "__main__":
    get_settings()
    print("MCP configuration valid.")
