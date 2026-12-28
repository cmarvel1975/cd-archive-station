"""Mirror object staging is cleaned up when installation fails."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class MirrorStagingCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = portal.Store(self.tmp.name)
        self.meta = {
            "item": "test-helper",
            "version": "1.0",
            "license": "MIT",
            "source": "https://example.invalid/source",
            "public": 0,
        }

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_replace_failure_removes_temp_file_and_does_not_register_object(self):
        url = "https://example.invalid/helper.bin"
        data = b"verified helper payload"
        digest = hashlib.sha256(data).hexdigest()
        mirror_dir = Path(self.tmp.name) / "mirror"

        with mock.patch.object(portal.os, "replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaisesRegex(OSError, "replace failure"):
                self.store.mirror_put(url, data, "file", self.meta)

        self.assertEqual(list(mirror_dir.glob(".*.part")), [])
        self.assertFalse((mirror_dir / digest).exists())
        self.assertIsNone(self.store.mirror_get(url))
        self.assertIsNone(self.store.one("select url from mirror where url=?", url))


if __name__ == "__main__":
    unittest.main()
