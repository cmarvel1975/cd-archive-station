"""A mirror cache hit must prove the on-disk bytes still match the pinned SHA-256."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class MirrorCacheIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = portal.Store(self.tmp.name)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_sync_repairs_cached_bytes_that_drifted_from_the_pinned_digest(self):
        url = "https://downloads.example.test/helper.zip"
        pinned = b"verified helper archive"
        digest = hashlib.sha256(pinned).hexdigest()
        meta = {
            "item": "Example helper",
            "version": "1.0.0",
            "license": "MIT",
            "source": "https://example.test/source",
            "public": 0,
        }
        self.store.mirror_put(url, pinned, "file", meta)
        row = self.store.mirror_get(url)
        Path(self.store.mirror_path(row)).write_bytes(b"damaged bytes")

        fetched = []

        def fetch(requested_url):
            fetched.append(requested_url)
            return pinned

        portal.mirror_sync(
            self.store,
            [{"url": url, "sha256": digest, **meta}],
            fetch=fetch,
            log=lambda _message: None,
        )

        repaired = self.store.mirror_get(url)
        self.assertEqual(fetched, [url])
        self.assertEqual(Path(self.store.mirror_path(repaired)).read_bytes(), pinned)
        self.assertEqual(repaired["sha256"], digest)

    def test_valid_cached_bytes_are_reused_without_upstream_fetch(self):
        url = "https://downloads.example.test/helper.zip"
        pinned = b"verified helper archive"
        digest = hashlib.sha256(pinned).hexdigest()
        meta = {
            "item": "Example helper",
            "version": "1.0.0",
            "license": "MIT",
            "source": "https://example.test/source",
            "public": 0,
        }
        self.store.mirror_put(url, pinned, "file", meta)

        def unexpected_fetch(_url):
            self.fail("valid pinned cache should not be fetched again")

        portal.mirror_sync(
            self.store,
            [{"url": url, "sha256": digest, **meta}],
            fetch=unexpected_fetch,
            log=lambda _message: None,
        )


if __name__ == "__main__":
    unittest.main()
