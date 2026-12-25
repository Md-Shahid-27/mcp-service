"""Guardrail boundaries independent of LangGraph, gRPC and Firecracker."""

import os
import unittest
from unittest.mock import patch

from runtime.guardrails import (
    validate_code,
    validate_item,
    validate_tool,
)


class ToolPolicyTests(unittest.TestCase):
    @patch.dict(os.environ, COMMAND_MAX_BYTES="4")
    def test_guest_payload_is_measured_in_bytes(self):
        for name in ("run_python", "run_shell"):
            self.assertEqual(validate_code(name, {"code": "🌍"}), "🌍")
        for args in ({"code": "🌍a"}, {"code": "x", "path": "x"}, {}, {"code": 1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_code("run_shell", args)
        with self.assertRaises(ValueError):
            validate_code("read_health", {"code": "x"})

    @patch.dict(os.environ, READ_ITEM_CHARS="6")
    def test_read_keys(self):
        self.assertEqual(validate_item("A-1_.b"), "A-1_.b")
        for key in (None, "a/b", "x'", "a\n", "", "1234567"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_item(key)

    @patch.dict(os.environ, TOOL_DESCRIPTION_CHARS="4")
    def test_registry_metadata(self):
        validate_tool("health_1", "test")
        for name in ("", "A", "x" * 57, "a.b", "0x"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_tool(name, "test")
        with self.assertRaises(ValueError):
            validate_tool("health", "12345")
