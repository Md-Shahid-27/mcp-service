import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import storage as s


class Storage(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, "ROOT", Path(folder)))

    def test_text(self):
        s.write_file("a.txt", "hello")
        s.write_file("a.txt", "🌍")
        self.assertEqual(s.read_file("a.txt"), "🌍")
        self.assertEqual(s.list_files(), ["a.txt"])

    def test_paths(self):
        for name in ("../a", "/etc/passwd", "a/b", ".", "..", ".env", "x\x00"):
            self.assertRaises(ValueError, s.read_file, name)
            self.assertRaises(ValueError, s.write_file, name, "x")

    def test_link(self):
        s.write_file("target", "safe")
        (s.ROOT / "link").symlink_to("target")
        self.assertRaises(OSError, s.write_file, "link", "bad")
        self.assertRaises(OSError, s.read_file, "link")
        self.assertEqual(s.read_file("target"), "safe")

    def test_limits(self):
        self.assertRaises(ValueError, s.write_file, "large", "🌍" * 4097)
        for i in range(32):
            s.write_file(str(i), "")
        self.assertRaises(ValueError, s.write_file, "extra", "")
        s.write_file("0", "ok")
