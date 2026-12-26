"""Build dist/Install-CDArchiveStation-<version>.ps1: one self-contained installer file."""
import base64, hashlib, io, os, re, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_FILES = ["cdarchive.py", "nested.py", "salvage.py", "redump.py", "cooked.py", "rawgen.py", "station_ui.py", "ui_call.py",
             "cdsector.py", "scsi.py", "deepread.py", "iso9660.py", "isowrite.py", "repair.py", "patches.py", "dvdifo.py", "tools.py", "mountplay.py", "share.py", "network.py", "direct.py", "drivecard.py", "beacon.py", "winerun.py", "wineextras.py", "importer.py", "imageconv.py", "movies.py", "artwork.py", "libmove.py", "safety.py", "hostos.py", "audioverify.py", "fixity.py", "discset.py", "protscan.py", "recovery.py", "subq.py", "musicbrainz.py", "musicflac.py", "chdcopy.py", "bugreport.py", "diagnose.py", "libreport.py", "drivehist.py", "iaget.py", "books.py", "multiget.py", "dlconns.py", "dlqueue.py", "epubpdf.py", "audiolib.py", "activation.py", "vault.py", "protrecord.py", "readrecord.py", "dvdcss.py", "dvdudf.py", "udf.py", "udfstream.py",
             "CDArchiveStation.ps1", "CDArchiveStation.Tray.ps1", "ui/index.html", "ui/activate.html"]
REDUMPER_TAG = "b779"


def main():
    version = open(os.path.join(ROOT, "VERSION")).read().strip()
    py_ver = re.search(r'APP_VERSION = "([^"]+)"', open(os.path.join(ROOT, "src", "cdarchive.py")).read()).group(1)
    gui_ver = re.search(r"\$AppVersion = '([^']+)'", open(os.path.join(ROOT, "src", "CDArchiveStation.ps1")).read()).group(1)
    ui_ver = re.search(r'APP_VERSION = "([^"]+)"', open(os.path.join(ROOT, "src", "station_ui.py")).read()).group(1)
    assert version == py_ver == gui_ver == ui_ver, \
        f"version mismatch: VERSION {version}, cdarchive.py {py_ver}, station_ui.py {ui_ver}, classic GUI {gui_ver}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in APP_FILES:
            z.write(os.path.join(ROOT, "src", f), f)
        z.write(os.path.join(ROOT, "installer", "cdarchive.ico"), "cdarchive.ico")
        z.writestr("VERSION", version + "\n")
        for f in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            z.write(os.path.join(ROOT, f), f)
    data = buf.getvalue()
    tpl = open(os.path.join(ROOT, "installer", "Install-CDArchiveStation.template.ps1"), encoding="utf-8").read()
    out = (tpl.replace("__VERSION__", version).replace("__REDUMPER_TAG__", REDUMPER_TAG)
              .replace("__PAYLOAD_SHA256__", hashlib.sha256(data).hexdigest())
              .replace("__PAYLOAD__", base64.b64encode(data).decode()))
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    path = os.path.join(ROOT, "dist", f"Install-CDArchiveStation-{version}.ps1")
    # UTF-8 with BOM and CRLF: what Windows PowerShell 5.1 reads correctly
    open(path, "w", encoding="utf-8-sig", newline="\r\n").write(out)
    print(path, os.path.getsize(path), "bytes; payload sha256", hashlib.sha256(data).hexdigest()[:12])


if __name__ == "__main__":
    main()
