"""A burned CD that holds GAME.ISO: damage is traced to the image's own files, and the image is proven
against redump.org by rebuilding its raw track."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import nested  # noqa: E402
import rawgen  # noqa: E402
from fakedisc import build_iso  # noqa: E402

INNER_N = 300
OUTER_N = 400
AT = 40          # where GAME.ISO starts on the outer disc


def blob(sectors, n):
    return b"".join(sectors.get(i, bytes(2048)) for i in range(n))


class NestedImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        inner = blob(build_iso(INNER_N, [("SETUP.EXE", 30, 20), ("OBJECTS.DSR", 100, 150)]), INNER_N)
        self.inner = inner
        outer = build_iso(OUTER_N, [("GAME.ISO", AT, INNER_N)], content={"GAME.ISO": inner})
        self.iso = os.path.join(self.tmp.name, "outer.iso")
        with open(self.iso, "wb") as f:
            f.write(blob(outer, OUTER_N))
        self.sha = hashlib.sha1(rawgen.sectors(0, inner)).hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def games(self, sha):
        return lambda sizes: [("Some Game (USA) (Disc 1)", [("t.bin", INNER_N * 2352, 0, sha)])] \
            if sizes == [INNER_N * 2352] else []

    def test_exact_copy_of_a_redump_disc(self):
        items = nested.check(self.iso, [], self.games(self.sha))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["path"], "\\GAME.ISO")
        self.assertEqual(items[0]["redump"]["exact"], "Some Game (USA) (Disc 1)")
        self.assertIn("exact copy of 'Some Game (USA) (Disc 1)'", nested.notes(items)[0])

    def test_damage_is_traced_into_the_image(self):
        items = nested.check(self.iso, [AT + 120, 5], self.games(self.sha))
        it = items[0]
        self.assertEqual(it["unreadable"], 1)
        self.assertEqual([f["path"] for f in it["damaged_files"]], ["\\OBJECTS.DSR"])
        self.assertIsNone(it["redump"]["exact"])
        text = " ".join(nested.notes(items))
        self.assertIn("OBJECTS.DSR", text)
        self.assertIn("no match possible yet", text)

    def test_different_image_is_not_called_exact(self):
        items = nested.check(self.iso, [], self.games("0" * 40))
        self.assertIsNone(items[0]["redump"]["exact"])
        self.assertIn("not an exact copy", nested.notes(items)[0])


    def test_notes_without_redump_candidates(self):
        # A nested image may have no size-matched redump entries. Reporting it
        # must not index candidates[0] when the candidate list is empty.
        cases = [
            {
                "path": "\\GAME.ISO",
                "volume": "GAME",
                "redump": None,
                "damaged_files": [],
                "unreadable": 0,
            },
            {
                "path": "\\GAME.ISO",
                "volume": "GAME",
                "redump": {"candidates": [], "exact": None},
                "damaged_files": [],
                "unreadable": 0,
            },
        ]
        for item in cases:
            with self.subTest(redump=item["redump"]):
                report = nested.notes([item])
                self.assertEqual(len(report), 1)
                self.assertIn("no redump.org entry has its size", report[0])

    def test_no_images_no_items(self):
        p = os.path.join(self.tmp.name, "plain.iso")
        with open(p, "wb") as f:
            f.write(blob(build_iso(100, [("README.TXT", 30, 1)]), 100))
        self.assertEqual(nested.check(p, [], self.games(self.sha)), [])


if __name__ == "__main__":
    unittest.main()
