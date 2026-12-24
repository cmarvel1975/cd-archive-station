"""The 0.25 look: one brand colour, real tokens, a logo and app icon, a phone layout, no emoji icons."""
import re
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT.joinpath("src", "ui", "index.html").read_text(encoding="utf-8")
CSS = "\n".join(re.findall(r"<style>(.*?)</style>", HTML, re.S))


def ico_sizes(path):
    data = path.read_bytes()
    _, kind, count = struct.unpack_from("<HHH", data, 0)
    assert kind == 1
    sizes = []
    for i in range(count):
        w, h = struct.unpack_from("<BB", data, 6 + 16 * i)
        sizes.append((w or 256, h or 256))
    return sizes


class TokenTests(unittest.TestCase):
    def test_both_themes_set_every_brand_and_status_token(self):
        roots = re.findall(r"(?::root|\[data-theme=\"?light\"?\])\s*\{([^}]*)\}", CSS)
        self.assertGreaterEqual(len(roots), 2, "a dark and a light token block")
        for block in roots[:2]:
            for t in ("--bg", "--surface", "--surface2", "--line", "--text", "--muted",
                      "--brand", "--brand-ink", "--ok", "--warn", "--bad", "--info"):
                self.assertRegex(block, r"%s\s*:" % re.escape(t), t)

    def test_the_old_effects_are_gone(self):
        for gone in ("aurora", "grain", "backdrop-filter:blur", "backdrop-filter: blur"):
            self.assertNotIn(gone, HTML, gone)

    def test_gradients_are_rare(self):
        # progress fills and the disc art may shade; buttons and surfaces never do
        self.assertLessEqual(len(re.findall(r"linear-gradient", CSS)), 8)
        prim = re.search(r"\.btn\.primary\s*\{([^}]*)\}", CSS).group(1)
        self.assertNotIn("gradient", prim)
        self.assertIn("var(--brand", prim)

    def test_reduced_motion_is_respected(self):
        self.assertIn("prefers-reduced-motion", CSS)


class LogoTests(unittest.TestCase):
    def test_logo_files_exist(self):
        svg = ROOT.joinpath("assets", "brand", "logo.svg").read_text(encoding="utf-8")
        self.assertIn('viewBox="0 0 64 64"', svg)
        self.assertIn("#E8B04B", svg.upper().replace("#e8b04b".upper(), "#E8B04B"))
        for png in ("logo-256.png", "logo-512.png"):
            self.assertEqual(ROOT.joinpath("assets", "brand", png).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_app_icon_has_every_windows_size(self):
        sizes = ico_sizes(ROOT / "installer" / "cdarchive.ico")
        for s in (16, 32, 48, 256):
            self.assertIn((s, s), sizes)

    def test_the_page_draws_the_same_logo(self):
        self.assertRegex(HTML, r'<svg class="logo[^"]*"[^>]*viewBox="0 0 64 64"')


class PhoneTests(unittest.TestCase):
    def test_phone_bar_and_drawer(self):
        self.assertIn('id="navmenu"', HTML)
        btn = re.search(r'<button[^>]*id="navmenu"[^>]*>', HTML).group(0)
        for attr in ("aria-label=", "aria-expanded=", "aria-controls=", "title="):
            self.assertIn(attr, btn)
        self.assertIn('id="navscrim"', HTML)
        self.assertRegex(CSS, r"@media\s*\(max-width:\s*820px\)")

    def test_no_zoom_on_a_phone(self):
        self.assertRegex(HTML, r"PHONE_W\s*=\s*820")
        fit = re.search(r"function fit\(\)\s*\{(.*?)\n\}", HTML, re.S).group(1)
        self.assertIn("PHONE_W", fit)

    def test_escape_closes_the_menu(self):
        self.assertRegex(HTML, r"Escape[^\n]*navopen|navopen[^\n]*Escape")


class LibraryTests(unittest.TestCase):
    def test_disc_library_cards_lead_with_the_cover(self):
        self.assertIn("poster", HTML)
        self.assertIn("No cover yet", HTML)  # never a fake cover
        self.assertRegex(HTML, r"(function|const) shortBadge")

    def test_cover_cards_open_from_the_keyboard(self):
        self.assertRegex(HTML, r'class="[^"]*\bposter"[^>]*role="button"[^>]*tabindex="0"')

    def test_empty_libraries_offer_the_next_step(self):
        self.assertIn("const emptyState", HTML)
        self.assertGreaterEqual(HTML.count("emptyState("), 3)
        self.assertIn("data-same", HTML)

    def test_home_shows_the_newest_games(self):
        self.assertIn('id="hm-shelf"', HTML)


class IconTests(unittest.TestCase):
    EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u26FF\u2705\u2B50\u2B55]")
    # the file tree's folder and file marks, the music note on song rows, and the window title's state mark
    ALLOWED = {"\U0001F4C1", "\U0001F4C4", "\u266A", "\u26A0"}

    def test_no_emoji_icons_in_buttons_or_notices(self):
        found = {c for c in self.EMOJI.findall(HTML)} - self.ALLOWED
        self.assertFalse(found, "emoji left: %r" % sorted(found))

    def test_icon_buttons_have_a_label_and_a_tooltip(self):
        for b in re.findall(r'<button[^>]*class="[^"]*iconbtn[^"]*"[^>]*>', HTML):
            self.assertIn("title=", b, b)
            self.assertIn("aria-label=", b, b)


class HealthBarTests(unittest.TestCase):
    """Owner 2026-12-24: the big green Library health block looked bad; icon buttons with tooltips fit better."""

    def test_health_is_a_slim_row_not_a_coloured_block(self):
        bar = re.search(r'<div class="([^"]*)" id="health"', HTML).group(1)
        self.assertIn("healthbar", bar)
        self.assertNotIn("verdict", bar)

    def test_library_tools_sit_in_one_menu(self):
        menu = re.search(r'<details class="tools" id="health-tools">(.*?)</details>', HTML, re.S).group(1)
        for i in ("health-prove", "health-chd", "health-par"):
            self.assertIn('id="%s"' % i, menu)
        self.assertRegex(menu, r'<summary class="iconbtn" title="[^"]+" aria-label="[^"]+">')

    def test_library_header_uses_icon_buttons(self):
        for i in ("imp-pick", "lib-export", "health-go", "bk-newfolder"):
            b = re.search(r'<button class="([^"]*)" id="%s"[^>]*>' % i, HTML)
            self.assertIn("iconbtn", b.group(1), i)


class AccessibilityTests(unittest.TestCase):
    """axe-core found these on 2026-12-24; keep them fixed."""

    def test_light_primary_buttons_use_dark_ink(self):
        self.assertNotRegex(CSS, r"data-theme=light\]\s*\.btn\.primary\s*\{[^}]*color:\s*#fff")

    def test_every_picker_has_a_name(self):
        for sel in re.findall(r"<select[^>]*>", HTML):
            sid = re.search(r'id="([^"]+)"', sel)
            named = "aria-label=" in sel or (sid and re.search(r'<label[^>]*for="%s"' % re.escape(sid.group(1)), HTML))
            self.assertTrue(named, sel)

    def test_no_empty_table_headers(self):
        self.assertNotIn("<th></th>", HTML)

    def test_cover_titles_are_not_headings_inside_buttons(self):
        self.assertNotIn('<div class="pbody"><h3>', HTML)


if __name__ == "__main__":
    unittest.main()
