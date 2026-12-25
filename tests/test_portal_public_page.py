"""Owner, 12-25 04:35 UTC: "make sure we have a nice public portal page". The front page says what the site is,
how a staff member gets the software (invite, sign in and make a key, download and activate), why it can be
trusted, and links to sign in; the CD Archive Station page lists the Vault and the same steps. No scripts, no
outside requests, and nothing that is not true of the portal."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class PublicPage(unittest.TestCase):
    def test_front_page_explains_the_site_and_how_to_get_in(self):
        h = portal.home_page(None)
        self.assertIn('href="/login"', h)
        steps = re.findall(r'<li class="step">', h)
        self.assertEqual(len(steps), 3)
        for word in ("invite", "activation key", "two-step sign-in", "SHA-256"):
            self.assertIn(word, h)
        for p in portal.PRODUCTS:
            self.assertIn(f'href="/software/{p["slug"]}"', h)
        self.assertNotIn("<script", h)
        self.assertIsNone(re.search(r'(src|href)="https?://', h), "no outside requests from the page")

    def test_signed_in_staff_get_their_portal_link_instead(self):
        h = portal.home_page({"name": "Ada", "admin": 0, "csrf": "x"})
        self.assertIn('href="/portal"', h)

    def test_cd_archive_station_page_lists_the_vault(self):
        p = next(x for x in portal.PRODUCTS if x["slug"] == portal.PRODUCT)
        self.assertIn("Off-site vault", [a for a, _ in p["points"]])
        self.assertIn('<li class="step">', portal.product_page(p, None))


if __name__ == "__main__":
    unittest.main()
