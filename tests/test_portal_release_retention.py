"""Release retention must not invalidate a successful publication on cleanup errors."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class ReleaseRetentionConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = portal.Store(self.tmp.name)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_cleanup_error_leaves_orphaned_old_file_but_new_release_live(self):
        with mock.patch.object(portal, "KEEP_RELEASES", 1):
            for version in ("1.0.0", "2.0.0"):
                directory = Path(self.store.rel_dir(portal.PRODUCT, version))
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "old.bin").write_bytes(version.encode())
                self.store.publish(portal.PRODUCT, version, "", ["old.bin"])

            new_dir = Path(self.store.rel_dir(portal.PRODUCT, "3.0.0"))
            new_dir.mkdir(parents=True, exist_ok=True)
            (new_dir / "new.bin").write_bytes(b"new release")

            real_remove = os.remove

            def fail_old_file(path, *args, **kwargs):
                if str(path).endswith(os.path.join("1.0.0", "old.bin")):
                    raise PermissionError("simulated locked old asset")
                return real_remove(path, *args, **kwargs)

            with mock.patch.object(portal.os, "remove", side_effect=fail_old_file):
                files = self.store.publish(portal.PRODUCT, "3.0.0", "new", ["new.bin"])

        self.assertEqual([r["version"] for r in self.store.releases(portal.PRODUCT)],
                         ["3.0.0", "2.0.0"] if portal.KEEP_RELEASES > 1 else ["3.0.0"])
        self.assertEqual(files[0]["name"], "new.bin")
        self.assertTrue((Path(self.store.rel_dir(portal.PRODUCT, "1.0.0")) / "old.bin").is_file())
        self.assertIsNone(self.store.one("select version from releases where product=? and version=?",
                                         portal.PRODUCT, "1.0.0"))


if __name__ == "__main__":
    unittest.main()
