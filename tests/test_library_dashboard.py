"""The Library page's at-a-glance tiles: the markup and the counting function are in the page."""
import re
import unittest
from pathlib import Path

import station_ui

HTML = (Path(station_ui.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")


class LibraryDashboard(unittest.TestCase):
    def test_tiles_container_sits_above_the_game_grid(self):
        self.assertIn('id="libdash"', HTML)
        self.assertLess(HTML.index('id="libdash"'), HTML.index('id="lib"'))

    def test_counts_cover_the_three_lists_worth_a_look(self):
        m = re.search(r"function libStats\(L\) \{(.*?)\n\}\n", HTML, re.S)
        self.assertIsNotNone(m, "libStats is defined")
        body = m.group(1)
        self.assertIn("p.expected", body)      # sets missing discs
        self.assertIn("FAILED", body)           # needs attention
        self.assertIn("!p.art", body)           # no cover art

    def test_each_filter_tile_redraws_the_grid(self):
        self.assertIn("LIBFILTER = LIBFILTER === b.dataset.f ? '' : b.dataset.f; drawLib();", HTML)


if __name__ == "__main__":
    unittest.main()
