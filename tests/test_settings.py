import os
import unittest
from unittest.mock import patch

from settings import get_settings


class ServerConfig(unittest.TestCase):
    def test_server_limits(self):
        with patch.dict(os.environ, READ_ITEM_CHARS="11", SESSION_TIMEOUT="45"):
            cfg = get_settings()
            self.assertEqual(cfg.sandbox.SESSION_TIMEOUT, 45)
            self.assertIn("{1,11}", cfg.tools.item_pattern)

    def test_reject_invalid_limits(self):
        for key, value in [
            ("RESOLVE_TIMEOUT", "5"),
            ("COMMAND_MAX_BYTES", "16385"),
            ("SESSION_TIMEOUT", "0"),
        ]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                with self.assertRaises(ValueError):
                    get_settings()
