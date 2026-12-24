"""The movie form's Disc box fills itself in (owner 12-24: "that should default to 1"), and Create never stays silent."""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui

HTML = (Path(__file__).resolve().parents[1] / "src" / "ui" / "index.html").read_text(encoding="utf-8")


class NextDiscTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.p = patch.object(station_ui, "movies_root", return_value=str(self.root))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.temp.cleanup()

    def test_a_new_movie_is_disc_1(self):
        ok, r = station_ui.movie_op({"op": "next_disc", "title": "PEE WEES BIG ADVENTURE"})
        self.assertTrue(ok)
        self.assertEqual(r["disc"], 1)

    def test_the_next_free_number_follows_the_discs_already_saved(self):
        (self.root / "PEE_WEES_BIG_ADVENTURE" / "Disc_01").mkdir(parents=True)
        (self.root / "PEE_WEES_BIG_ADVENTURE" / "Disc_02").mkdir()
        ok, r = station_ui.movie_op({"op": "next_disc", "title": "PEE WEES BIG ADVENTURE"})
        self.assertEqual(r["disc"], 3)

    def test_a_blank_title_is_disc_1(self):
        ok, r = station_ui.movie_op({"op": "next_disc", "title": ""})
        self.assertTrue(ok)
        self.assertEqual(r["disc"], 1)

    def test_a_scan_says_which_disc_number_comes_next(self):
        scan = {"source": "F:\\", "kind": "dvd", "label": "PEE_WEES_BIG_ADVENTURE", "whole_disc": True,
                "items": [{"id": "VTS_01", "name": "Title set 1", "files": [], "size": 1}]}
        (self.root / "PEE_WEES_BIG_ADVENTURE" / "Disc_01").mkdir(parents=True)
        import movies
        with patch.object(movies, "scan", return_value=scan):
            ok, r = station_ui.movie_op({"op": "scan", "source": "F:"})
        self.assertEqual(r["next_disc"], 2)


class FormTests(unittest.TestCase):
    def go_handler(self):
        return HTML[HTML.index("$('#mv-go').onclick"):HTML.index("function drawMovie")]

    def test_the_disc_box_is_filled_in_after_a_scan(self):
        show = HTML[HTML.index("function mvShow"):HTML.index("async function mvScan")]
        self.assertIn("next_disc", show)
        self.assertIn("#mv-disc", show)

    def test_changing_the_title_looks_up_the_disc_number_again(self):
        self.assertRegex(HTML, r"\$\('#mv-title'\)\.(onchange|oninput)")
        self.assertIn("op:'next_disc'", HTML)

    def test_create_never_returns_without_telling_the_owner(self):
        go = self.go_handler()
        self.assertNotRegex(go, r"if \(!MV\.scan\) return;")
        self.assertIn("Scan the disc", go)

    def test_create_shows_it_is_working_and_shows_errors_on_the_form(self):
        go = self.go_handler()
        self.assertIn("disabled = true", go)
        self.assertIn("#mv-goerr", go)
        self.assertIn('id="mv-goerr"', HTML)


if __name__ == "__main__":
    unittest.main()
