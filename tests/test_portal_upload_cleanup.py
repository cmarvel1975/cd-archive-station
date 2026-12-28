"""Release uploads remove partial staging files when an input stream fails."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class BrokenStream:
    def __init__(self):
        self.calls = 0

    def read(self, size):
        self.calls += 1
        if self.calls == 1:
            return b"new"
        raise OSError("simulated interrupted upload")


class ReleaseUploadCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = portal.Store(self.tmp.name)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_interrupted_upload_removes_staging_file_and_preserves_existing_release(self):
        product, version, name = portal.PRODUCT, "1.2.3", "setup.exe"
        directory = self.store.rel_dir(product, version)
        os.makedirs(directory, exist_ok=True)
        destination = os.path.join(directory, name)
        with open(destination, "wb") as f:
            f.write(b"previous verified release")

        with self.assertRaisesRegex(OSError, "interrupted upload"):
            self.store.put_file(product, version, name, BrokenStream(), 20,
                                hashlib.sha256(b"new upload").hexdigest())

        with open(destination, "rb") as f:
            self.assertEqual(f.read(), b"previous verified release")
        self.assertEqual(list(Path(directory).glob(f".{name}.*.part")), [])


if __name__ == "__main__":
    unittest.main()
