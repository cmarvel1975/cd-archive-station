"""0.26.1: every helper program the app downloads comes from the staff portal's pinned copy first; the outside
site is only the fallback. The portal's list (portal/mirror.json) must pin the same files the app checks."""
import json
import os
import re
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))
import tools  # noqa: E402
import wineextras  # noqa: E402

UP = "https://github.com/superg/redumper/releases/download/b779/redumper-b779-linux-x64.zip"


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class HelperDownloads(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.answers = {}
        p = mock.patch.object(tools, "_get_once", side_effect=self.fake)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, tools, "MIRROR", tools.MIRROR)

    def fake(self, url, timeout, headers=None):
        self.calls.append((url, dict(headers or {})))
        a = self.answers.get(url.split("?")[0], b"upstream")
        if isinstance(a, Exception):
            raise a
        return a

    def test_the_portal_copy_comes_first_with_this_pcs_activation(self):
        tools.MIRROR = ("https://portal.test", lambda: "tok123")
        self.answers["https://portal.test/api/v1/mirror"] = b"pinned copy"
        self.assertEqual(tools._get(UP), b"pinned copy")
        url, h = self.calls[0]
        self.assertEqual(url, "https://portal.test/api/v1/mirror?url=" + urllib.parse.quote(UP, safe=""))
        self.assertEqual(h.get("Authorization"), "Bearer tok123")
        self.assertEqual(len(self.calls), 1)

    def test_falls_back_to_the_outside_site_when_the_portal_has_no_copy_or_is_down(self):
        tools.MIRROR = ("https://portal.test", lambda: None)
        for err in (urllib.error.HTTPError("u", 404, "Not mirrored", {}, None),
                    urllib.error.HTTPError("u", 401, "not activated", {}, None),
                    urllib.error.URLError("no route")):
            self.calls.clear()
            self.answers["https://portal.test/api/v1/mirror"] = err
            self.assertEqual(tools._get(UP), b"upstream")
            self.assertEqual([c[0] for c in self.calls][-1], UP)
            self.assertNotIn("Authorization", self.calls[0][1])          # not activated: no token sent

    def test_without_a_portal_only_the_outside_site_is_asked(self):
        tools.MIRROR = None
        self.assertEqual(tools._get(UP), b"upstream")
        self.assertEqual([c[0] for c in self.calls], [UP])

    def test_both_programs_point_helpers_at_the_portal(self):
        self.assertIn("tools.MIRROR = (activation.portal(", read("src", "station_ui.py"))
        self.assertIn("tools.MIRROR = (activation.portal(", read("src", "cdarchive.py"))


class PinsMatchThePortalList(unittest.TestCase):
    def setUp(self):
        self.list = json.loads(read("portal", "mirror.json"))["helpers"]
        self.by_url = {e["url"]: e for e in self.list if "url" in e}
        self.by_repo = {e["github"]: e for e in self.list if "github" in e}

    def test_fixed_downloads_have_the_same_checksum_as_the_app(self):
        for spec in (tools.WINCDEMU, tools.DIRECTX, wineextras.EXTRAS["cncddraw"], wineextras.EXTRAS["dxvk"]):
            self.assertEqual(self.by_url[spec["url"]]["sha256"], spec["sha256"], spec["url"])

    def test_github_helpers_pin_the_tags_and_files_the_app_asks_for(self):
        r = self.by_repo[tools.REDUMPER["repo"]]
        self.assertEqual(r["tag"], tools.REDUMPER["tag"])
        self.assertTrue(r["public"])
        for arch in ("linux-x64", "linux-arm64", "windows-x64"):
            name = f"redumper-{tools.REDUMPER['tag']}-{arch}.zip"
            self.assertTrue(any(re.search(p, name) for p in r["assets"]), name)
        z = self.by_repo[tools.SEVENZIP["repo"]]
        self.assertEqual(z["tag"], tools.SEVENZIP["tag"])
        for name, _ in (tools.SEVENZIP["sevenzr"], tools.SEVENZIP["full"]):
            self.assertTrue(any(re.search(p, name) for p in z["assets"]), name)
        m = self.by_repo[tools.MAME["repo"]]
        self.assertEqual(m["tag"], tools.MAME["tag"])
        dl = self.by_repo[tools.DOSBOX_REPO]
        self.assertTrue(dl["latest"])
        self.assertTrue(any(re.search(p, tools.DOSBOX_LINUX["url"].rsplit("/", 1)[-1]) for p in dl["assets"]))
        for repo in (tools.CLOUDFLARED_REPO, tools.FFMPEG_REPO, tools.PROTECTIONSCAN_REPO, tools.PAR2_REPO):
            self.assertTrue(self.by_repo[repo].get("latest"), repo)     # the app's "newest" = our pinned copy
        for tpl in ("Install-CDArchiveStation.template.ps1", "setup.template.ps1"):
            self.assertIn(self.by_repo["superg/redumper"]["tag"],
                          read("tools", "build_installer.py") + read("tools", "build_msi.py"))

    def test_the_windows_installers_ask_the_portal_first_and_keep_their_checks(self):
        py = next(e for e in self.list if e["item"].startswith("Python"))
        self.assertTrue(py["public"])
        for tpl in ("Install-CDArchiveStation.template.ps1", "setup.template.ps1"):
            s = read("installer", tpl)
            self.assertIn("/api/v1/mirror?url=", s, tpl)
            self.assertIn(py["url"], s, tpl)
            self.assertIn("Get-AuthenticodeSignature", s, tpl)          # Python: still the PSF signature check
            self.assertIn("does not match GitHub's published SHA-256", s, tpl)   # redumper: still the digest check
            self.assertLess(s.index("Get-FromPortal $pyUrl"), s.index("Invoke-WebRequest $pyUrl"), tpl)


if __name__ == "__main__":
    unittest.main()
