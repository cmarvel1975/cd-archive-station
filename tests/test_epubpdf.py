"""EPUB -> PDF (src/epubpdf.py): the pages are joined in reading order with anything active taken out, and the
PC's own browser prints them to a PDF. The browser is faked here; a real Edge/Chromium run is checked by hand."""
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import books  # noqa: E402
import epubpdf  # noqa: E402

CONTAINER = '''<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'''
OPF = '''<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>The Cat</dc:title></metadata>
<manifest><item id="c2" href="Text/ch2.xhtml" media-type="application/xhtml+xml"/>
<item id="c1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>
<item id="css" href="Styles/book.css" media-type="text/css"/><item id="img" href="Images/cat.jpg" media-type="image/jpeg"/></manifest>
<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>'''
CH1 = '''<html xmlns="http://www.w3.org/1999/xhtml"><head><link rel="stylesheet" href="../Styles/book.css"/>
<link rel="stylesheet" href="http://evil.example/x.css"/><script>alert(1)</script></head>
<body onload="steal()"><h1>Chapter one</h1><img src="../Images/cat.jpg" onerror="x()"/><a href="https://evil.example/">web</a>
<a href="ch2.xhtml#top">next</a><iframe src="http://evil.example/"></iframe><script src="x.js"/></body></html>'''
CH2 = '<html><body><h1 id="top">Chapter two</h1><p>The end.</p></body></html>'


def make_epub(path, extra=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", OPF)
        z.writestr("OEBPS/Text/ch1.xhtml", CH1)
        z.writestr("OEBPS/Text/ch2.xhtml", CH2)
        z.writestr("OEBPS/Styles/book.css", "h1{color:red}")
        z.writestr("OEBPS/Images/cat.jpg", b"\xff\xd8\xff fake jpeg")
        for k, v in (extra or {}).items():
            z.writestr(k, v)


class EpubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.epub = os.path.join(self.dir, "cat.epub")
        make_epub(self.epub)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pages_are_joined_in_reading_order_each_on_a_new_page(self):
        html, title = epubpdf.epub_html(self.epub, os.path.join(self.dir, "w"))
        text = open(html, encoding="utf-8").read()
        self.assertEqual(title, "The Cat")
        self.assertLess(text.index("Chapter one"), text.index("Chapter two"))
        self.assertEqual(text.count('<section class="epub-page">'), 2)
        self.assertIn("break-before:page", text)

    def test_nothing_that_runs_or_reaches_the_internet_is_left(self):
        html, _ = epubpdf.epub_html(self.epub, os.path.join(self.dir, "w"))
        text = open(html, encoding="utf-8").read()
        for bad in ("<script", "alert(1)", "onload", "onerror", "<iframe", "evil.example"):
            self.assertNotIn(bad, text)
        self.assertIn("Content-Security-Policy", text)
        self.assertIn("script-src 'none'", text)

    def test_pictures_and_styles_point_at_the_unpacked_files(self):
        html, _ = epubpdf.epub_html(self.epub, os.path.join(self.dir, "w"))
        text = open(html, encoding="utf-8").read()
        self.assertIn("cat.jpg", text)
        self.assertIn("book.css", text)
        self.assertIn("file:", text)
        self.assertIn("ch2.xhtml#top", text)

    def test_a_file_name_pointing_outside_the_epub_is_refused(self):
        bad = os.path.join(self.dir, "bad.epub")
        make_epub(bad, {"../../evil.txt": "x"})
        with self.assertRaisesRegex(epubpdf.EpubError, "outside"):
            epubpdf.epub_html(bad, os.path.join(self.dir, "w2"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil.txt")))

    def test_a_damaged_epub_says_so(self):
        p = os.path.join(self.dir, "broken.epub")
        Path(p).write_bytes(b"not a zip")
        with self.assertRaisesRegex(epubpdf.EpubError, "damaged"):
            epubpdf.epub_html(p, os.path.join(self.dir, "w3"))

    def test_the_browser_prints_with_no_network_and_a_real_pdf_is_kept(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            out = next(c.split("=", 1)[1] for c in cmd if c.startswith("--print-to-pdf="))
            Path(out).write_bytes(b"%PDF-1.7\n" + b"x" * 500)
        pdf = os.path.join(self.dir, "cat.pdf")
        title = epubpdf.convert(self.epub, pdf, "/usr/bin/chromium", os.path.join(self.dir, "w4"), run=fake_run)
        self.assertEqual(title, "The Cat")
        self.assertTrue(Path(pdf).read_bytes().startswith(b"%PDF-"))
        self.assertIn("--disable-component-update", seen["cmd"])
        self.assertIn("--proxy-server=http://127.0.0.1:9", seen["cmd"])
        self.assertTrue(seen["cmd"][-1].startswith("file:"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "w4", "out.pdf")))

    def test_no_pdf_from_the_browser_is_an_error_and_leaves_nothing(self):
        pdf = os.path.join(self.dir, "cat.pdf")
        with self.assertRaisesRegex(epubpdf.EpubError, "did not make a PDF"):
            epubpdf.convert(self.epub, pdf, "/usr/bin/chromium", os.path.join(self.dir, "w5"), run=lambda cmd, **kw: None)
        self.assertFalse(os.path.exists(pdf))

    def test_a_browser_is_found_on_linux_by_name(self):
        self.assertEqual(epubpdf.find_browser(which=lambda n: "/usr/bin/chromium" if n == "chromium" else None), "/usr/bin/chromium")
        self.assertIsNone(epubpdf.find_browser(which=lambda n: None))
        self.assertEqual(epubpdf.find_browser(edge="C:/Edge/msedge.exe"), "C:/Edge/msedge.exe")

    def test_the_new_pdf_is_added_to_the_book(self):
        root = os.path.join(self.dir, "books")
        os.makedirs(os.path.join(root, "The_Cat"))
        Path(root, "The_Cat", "cat.epub").write_bytes(b"x")
        import json
        json.dump({"title": "The Cat", "files": [{"file": "cat.epub", "format": "EPUB", "size": 1}]},
                  open(os.path.join(root, "The_Cat", "book.json"), "w"))
        Path(root, "The_Cat", "cat.pdf").write_bytes(b"%PDF-1.7 made")
        books.add_made(root, "The_Cat", os.path.join(root, "The_Cat", "cat.pdf"), "PDF", "cat.epub")
        b = books.library(root)[0]
        self.assertEqual(b["read"], "cat.pdf")
        self.assertEqual([(f["file"], f["format"], f["made"]) for f in b["files"]], [("cat.epub", "EPUB", False), ("cat.pdf", "PDF", True)])
        with self.assertRaises(ValueError):
            books.add_made(root, "The_Cat", os.path.join(self.dir, "cat.pdf"), "PDF", "cat.epub")


if __name__ == "__main__":
    unittest.main()
