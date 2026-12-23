"""Make a PDF from an EPUB, with the web browser that is already on the PC (Edge on Windows; Chromium, Chrome or
Edge on Linux). No extra program to install.

An EPUB is a ZIP of web pages (XHTML) listed in reading order in its OPF file. epub_html() unpacks it into a work
folder and joins the pages, in that order, into one web page, each chapter on a new page. Anything that could run
or fetch from the internet is taken out first: <script>, <iframe>, <object>, <embed>, on...= handlers and remote
links; a Content-Security-Policy allows no scripts and only local files, and the browser runs with no network
(its proxy is a closed local port) and a throw-away profile. (Chromium's scriptEnabled=false switch stops
--print-to-pdf from writing anything, so scripts are kept out by removing them and by the CSP instead.) convert() then has the browser print that page to a PDF (headless, no window) and checks the result is
a real PDF.
"""
import os
import posixpath
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

MAX_FILES = 5000
MAX_BYTES = 1 << 30                                      # 1 GB unpacked is far more than any real e-book
CSP = ("default-src 'none'; img-src file: data:; style-src 'unsafe-inline' file:; font-src file: data:; "
       "media-src 'none'; script-src 'none'")
BAD_TAGS = re.compile(r"<(script|iframe|object|embed|form|base|meta)\b[^>]*?(/>|>.*?</\1\s*>)", re.I | re.S)
BAD_SINGLE = re.compile(r"<(script|iframe|object|embed|form|base|meta)\b[^>]*>", re.I)
HANDLERS = re.compile(r"""\son[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
REF = re.compile(r"""(\s(?:src|href|xlink:href|poster)\s*=\s*)("([^"]*)"|'([^']*)')""", re.I)
CSS_URL = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I)


class EpubError(ValueError):
    pass


def _unpack(epub, dest):
    """Unpack the EPUB into dest; refuse names that would land outside it, and absurd sizes."""
    try:
        z = zipfile.ZipFile(epub)
    except (OSError, zipfile.BadZipFile) as e:
        raise EpubError("This EPUB file is damaged (it is not a ZIP file).") from e
    with z:
        infos = z.infolist()
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
            raise EpubError("This EPUB is far too big to be a book.")
        root = os.path.realpath(dest)
        for i in infos:
            name = i.filename.replace("\\", "/")
            if name.startswith("/") or ":" in name.split("/")[0] or ".." in name.split("/"):
                raise EpubError("This EPUB has a file name that points outside it; it was not converted.")
            target = os.path.realpath(os.path.join(dest, *[p for p in name.split("/") if p]))
            if not (target == root or target.startswith(root + os.sep)):
                raise EpubError("This EPUB has a file name that points outside it; it was not converted.")
            if i.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(i) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _xml(path):
    try:
        return ET.parse(path).getroot()
    except (OSError, ET.ParseError) as e:
        raise EpubError("This EPUB's table of contents can't be read.") from e


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def spine(dest):
    """(title, [absolute paths of the pages in reading order]) from META-INF/container.xml and the OPF."""
    c = _xml(os.path.join(dest, "META-INF", "container.xml"))
    opf_rel = next((e.get("full-path") for e in c.iter() if _local(e.tag) == "rootfile" and e.get("full-path")), None)
    if not opf_rel:
        raise EpubError("This EPUB doesn't say where its contents are.")
    opf = os.path.join(dest, *opf_rel.split("/"))
    o = _xml(opf)
    base = os.path.dirname(opf)
    title = next((e.text.strip() for e in o.iter() if _local(e.tag) == "title" and e.text and e.text.strip()), "")
    items = {e.get("id"): e for e in o.iter() if _local(e.tag) == "item"}
    pages = []
    for ref in (e for e in o.iter() if _local(e.tag) == "itemref"):
        it = items.get(ref.get("idref"))
        if it is None or "html" not in (it.get("media-type") or "") and not re.search(r"\.x?html?$", it.get("href") or "", re.I):
            continue
        p = os.path.realpath(os.path.join(base, *urllib.parse.unquote(it.get("href", "")).split("/")))
        if p.startswith(os.path.realpath(dest) + os.sep) and os.path.isfile(p):
            pages.append(p)
    if not pages:
        raise EpubError("This EPUB has no pages to convert.")
    return title, pages


def _file_uri(path):
    return "file:" + urllib.request.pathname2url(os.path.abspath(path))


def _rewrite(html, page_dir, dest):
    """Local links point at the unpacked files (as file: addresses); anything remote is dropped."""
    root = os.path.realpath(dest)

    def fix(m):
        v = m.group(3) if m.group(3) is not None else m.group(4)
        if v.startswith("#") or v.startswith("data:image/"):
            return m.group(0)
        if re.match(r"^[a-z][a-z0-9+.-]*:", v, re.I) or v.startswith("//"):
            return m.group(1) + '""'                     # http:, javascript:, file: ... never followed
        path = urllib.parse.unquote(v.split("#")[0].split("?")[0])
        full = os.path.realpath(os.path.join(page_dir, *path.split("/")))
        if not (full.startswith(root + os.sep) and os.path.isfile(full)):
            return m.group(1) + '""'
        frag = "#" + v.split("#", 1)[1] if "#" in v else ""
        return f'{m.group(1)}"{_file_uri(full)}{frag}"'
    return REF.sub(fix, html)


def _clean(html):
    html = BAD_TAGS.sub("", html)
    html = BAD_SINGLE.sub("", html)
    return HANDLERS.sub("", html)


def epub_html(epub, work):
    """Unpack the EPUB into work/ and write work/book.html with every page in order. Returns (path, title)."""
    dest = os.path.join(work, "epub")
    os.makedirs(dest, exist_ok=True)
    _unpack(epub, dest)
    title, pages = spine(dest)
    heads, bodies = [], []
    seen_css = set()
    for p in pages:
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        d = os.path.dirname(p)
        head = re.search(r"<head[^>]*>(.*?)</head>", text, re.I | re.S)
        for link in re.findall(r"<link\b[^>]*>", head.group(1) if head else "", re.I):
            if re.search(r"""rel\s*=\s*["']?stylesheet""", link, re.I):
                fixed = _rewrite(link, d, dest)
                if fixed not in seen_css and 'href=""' not in fixed:
                    seen_css.add(fixed)
                    heads.append(fixed)
        for st in re.findall(r"<style\b[^>]*>.*?</style>", head.group(1) if head else "", re.I | re.S):
            heads.append(CSS_URL.sub(lambda m: "none" if re.match(r"^[a-z]+:", m.group(2), re.I) else m.group(0), st))
        body = re.search(r"<body[^>]*>(.*)</body>", text, re.I | re.S)
        inner = body.group(1) if body else text
        bodies.append(f'<section class="epub-page">{_rewrite(_clean(inner), d, dest)}</section>')
    out = os.path.join(work, "book.html")
    esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")   # noqa: E731
    with open(out, "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html><html><head><meta charset="utf-8">'
                f'<meta http-equiv="Content-Security-Policy" content="{CSP}"><title>{esc(title)}</title>'
                + "".join(_clean_link(h) for h in heads) +
                '<style>.epub-page{break-before:page}.epub-page:first-child{break-before:auto}'
                'img,svg{max-width:100%;height:auto}body{margin:0}@page{margin:18mm 16mm}</style></head><body>'
                + "".join(bodies) + "</body></html>")
    return out, title


def _clean_link(h):
    return HANDLERS.sub("", h)


def find_browser(edge=None, which=shutil.which):
    """A browser that can print a page to PDF without a window, or None."""
    if edge:
        return edge
    for name in ("microsoft-edge", "microsoft-edge-stable", "chromium-browser", "chromium", "google-chrome",
                 "google-chrome-stable"):
        p = which(name)
        if p:
            return p
    return None


def convert(epub, pdf, browser, work, timeout=900, run=subprocess.run, flags=0):
    """EPUB -> PDF with a headless browser. The browser writes into the work folder (an absolute path ending in
    .pdf: Edge on Windows writes nothing for a relative path), then the PDF is moved to pdf. Returns the title."""
    work = os.path.abspath(work)
    html, title = epub_html(epub, work)
    part = os.path.join(work, "out.pdf")
    profile = os.path.join(work, "browser")
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--disable-sync", "--disable-component-update",
           "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>", "--no-pdf-header-footer",
           f"--user-data-dir={profile}", f"--print-to-pdf={part}", _file_uri(html)]
    kw = {"creationflags": flags} if flags else {}
    try:
        run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=timeout, **kw)
    except subprocess.TimeoutExpired as e:
        raise EpubError("Making the PDF took too long and was stopped.") from e
    except OSError as e:
        raise EpubError(f"The browser could not be started to make the PDF: {e}") from e
    try:
        with open(part, "rb") as f:
            ok = f.read(5) == b"%PDF-"
    except OSError:
        ok = False
    if not ok or os.path.getsize(part) < 200:
        try:
            os.remove(part)
        except OSError:
            pass
        raise EpubError("The browser did not make a PDF from this EPUB.")
    shutil.move(part, pdf)                             # the work folder may be on another drive than the library
    return title
