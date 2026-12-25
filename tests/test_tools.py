"""Tool data boundaries, using local demo rows only."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from runtime.tools.client import bridge_environment
from runtime.tools.readonly import query
from runtime.tools.reads import fetch_value
from runtime.tools.registry import catalog_rows


class ToolBoundaries(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.db = folder / "tools.db"
        self.enterContext(patch.dict(os.environ, CATALOG=str(self.db), EXPORT_DB=str(self.db)))
        with closing(sqlite3.connect(self.db)) as db:
            for fixture in ("registry.sql", "demo.sql"):
                db.executescript(Path(fixture).read_text())

    def test_database_is_read_only(self):
        with self.assertRaises(sqlite3.OperationalError):
            query(str(self.db), "DELETE FROM published")
        self.assertEqual(fetch_value("health", "checkout"), "healthy")

    def test_catalog_rejects_malformed_name(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(
                "INSERT INTO tools (name,description,dataset) VALUES ('bad name','test','health')"
            )
            db.commit()
        with self.assertRaises(ValueError):
            catalog_rows()

    def test_provider_key_stays_out_of_bridge(self):
        with patch.dict(
            os.environ, OPENAI_API_KEY="example", OPENAI_API_KEY_ENV="MY_TOKEN", MY_TOKEN="example"
        ):
            env = bridge_environment()
        self.assertTrue({"REGISTRY_SOCKET", "READ_SOCKET", "SANDBOX_SOCKET"} <= env.keys())
        self.assertTrue({"OPENAI_API_KEY", "MY_TOKEN"}.isdisjoint(env))
