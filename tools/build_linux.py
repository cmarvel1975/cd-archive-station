"""Build the Linux packages: dist/cd-archive-station_<v>_all.deb (Ubuntu, Debian) and
dist/cd-archive-station-<v>-1.noarch.rpm (Fedora).

Both install the same files:
  /opt/cd-archive-station/            the app (Python, no compiled parts) and its page
  /usr/bin/cd-archive-station         the launcher (also what the in-app updater starts again)
  /usr/share/applications/…desktop    menu entry
  /usr/share/icons/hicolor/…/apps/    icon
  /usr/share/metainfo/…metainfo.xml   software-centre entry

Dependencies are split the way the app uses them:
  required     python3, udisks2 (mount images without root), pkexec (updates), xdg-utils (open folders),
               notify-send, zenity (file pickers), secret-tool (keyring for the VirusTotal key and tokens),
               eject, systemd-inhibit (keep awake while reading)
  recommended  a browser for the app window, 7-Zip, DOSBox, FFmpeg, ClamAV (+ signature updates), Wine
Every recommended one is checked by the app's Helper programs card, which names the install command.

Usage:  python3 tools/build_linux.py            builds both (the .rpm needs rpmbuild)
        python3 tools/build_linux.py deb|rpm    builds one
"""
import io
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from build_msi import APP_FILES  # noqa: E402  the same list the Windows installer ships

NAME = "cd-archive-station"
APP_DIR = "/opt/cd-archive-station"
HOMEPAGE = "https://github.com/cmarvel1975/cd-archive-station"
MAINTAINER = "CD Archive Station <cmarvel1975@users.noreply.github.com>"
SUMMARY = "Archive PC game CDs and home DVDs into verified disc images"
DESCRIPTION = """CD Archive Station reads PC game CDs sector by sector (raw reads with C2 error flags,
EDC/ECC repair), checks every image against redump.org, keeps one verified original per disc and
lets you mount and play the images, repair damaged files from clean public sources, turn home
DVDs into MP4 and share the library privately with people you trust."""

DEB_DEPENDS = ["python3 (>= 3.10)", "udisks2", "pkexec | policykit-1", "xdg-utils", "libnotify-bin", "zenity",
               "libsecret-tools", "eject", "systemd"]
DEB_RECOMMENDS = ["firefox | chromium | chromium-browser | www-browser", "7zip | p7zip-full", "dosbox-staging | dosbox",
                  "ffmpeg", "clamav", "wine", "mame-tools"]
RPM_REQUIRES = ["python3 >= 3.10", "udisks2", "polkit", "xdg-utils", "libnotify", "zenity", "libsecret",
                "util-linux", "systemd"]
RPM_RECOMMENDS = ["(firefox or chromium)", "7zip", "dosbox-staging", "ffmpeg-free", "clamav", "clamav-freshclam", "wine", "mame-tools"]

MODPROBE = "modprobe sg >/dev/null 2>&1 || :\n"   # now; usr/lib/modules-load.d loads it at every boot

LAUNCHER = f"""#!/bin/sh
# CD Archive Station: opens the app window (a second start only brings the open window forward).
exec python3 {APP_DIR}/station_ui.py "$@"
"""

DESKTOP = f"""[Desktop Entry]
Type=Application
Name=CD Archive Station
GenericName=Disc archiver
Comment={SUMMARY}
Exec=cd-archive-station
Icon={NAME}
Terminal=false
Categories=Utility;Archiving;
Keywords=CD;DVD;ISO;redump;archive;disc;image;
StartupNotify=true
"""


def metainfo(version):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>io.github.cmarvel1975.cd_archive_station</id>
  <name>CD Archive Station</name>
  <summary>{SUMMARY}</summary>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>MIT</project_license>
  <description><p>{' '.join(DESCRIPTION.split())}</p></description>
  <launchable type="desktop-id">{NAME}.desktop</launchable>
  <url type="homepage">{HOMEPAGE}</url>
  <releases><release version="{version}" date="{time.strftime('%Y-%m-%d')}"/></releases>
</component>
"""


def ico_largest_png(path):
    """The biggest PNG image inside a Windows .ico (the app icon is PNG-compressed at every size)."""
    data = open(path, "rb").read()
    _, typ, count = struct.unpack_from("<HHH", data, 0)
    best = None
    for i in range(count):
        w, h, _, _, _, _, size, off = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        w, h = w or 256, h or 256
        blob = data[off:off + size]
        if blob[:8] == b"\x89PNG\r\n\x1a\n" and (best is None or w * h > best[0]):
            best = (w * h, w, blob)
    if not best:
        raise SystemExit("the icon has no PNG image inside")
    return best[1], best[2]


def version():
    return open(os.path.join(ROOT, "VERSION")).read().strip()


def stage(dest):
    """Lay out every installed file under dest (a fake root). Returns the icon size."""
    shutil.rmtree(dest, ignore_errors=True)
    app = dest + APP_DIR
    os.makedirs(os.path.join(app, "ui"))
    for f in APP_FILES:
        if f.endswith(".py"):
            shutil.copy2(os.path.join(ROOT, "src", f), os.path.join(app, f))
    for page in ("index.html", "activate.html"):
        shutil.copy2(os.path.join(ROOT, "src", "ui", page), os.path.join(app, "ui", page))
    with open(os.path.join(app, "VERSION"), "w") as f:
        f.write(version() + "\n")
    size, png = ico_largest_png(os.path.join(ROOT, "installer", "cdarchive.ico"))
    with open(os.path.join(app, "cdarchive.png"), "wb") as f:
        f.write(png)
    os.makedirs(dest + "/usr/bin")
    with open(dest + "/usr/bin/" + NAME, "w") as f:
        f.write(LAUNCHER)
    os.chmod(dest + "/usr/bin/" + NAME, 0o755)
    os.makedirs(dest + "/usr/share/applications")
    with open(dest + f"/usr/share/applications/{NAME}.desktop", "w") as f:
        f.write(DESKTOP)
    icon_dir = dest + f"/usr/share/icons/hicolor/{size}x{size}/apps"
    os.makedirs(icon_dir)
    with open(os.path.join(icon_dir, NAME + ".png"), "wb") as f:
        f.write(png)
    os.makedirs(dest + "/usr/share/metainfo")
    with open(dest + "/usr/share/metainfo/io.github.cmarvel1975.cd_archive_station.metainfo.xml", "w") as f:
        f.write(metainfo(version()))
    os.makedirs(dest + "/usr/lib/modules-load.d")       # sg: the generic SCSI device redumper reads through
    with open(dest + f"/usr/lib/modules-load.d/{NAME}.conf", "w") as f:
        f.write("sg\n")
    doc = dest + f"/usr/share/doc/{NAME}"
    os.makedirs(doc)
    for f in ("CHANGELOG.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(os.path.join(ROOT, f), os.path.join(doc, f))
    with open(os.path.join(doc, "copyright"), "w") as f:
        f.write(f"Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\nUpstream-Name: {NAME}\n"
                f"Source: {HOMEPAGE}\n\nFiles: *\nCopyright: 2026 Shawn (cmarvel1975) and CD Archive Station contributors\n"
                "License: MIT\n See /usr/share/doc/" + NAME + "/LICENSE\n")
    for dp, dns, fs in os.walk(dest):            # predictable modes: 755 folders/launcher, 644 everything else
        for d in dns:
            os.chmod(os.path.join(dp, d), 0o755)
        for f in fs:
            p = os.path.join(dp, f)
            if p != dest + "/usr/bin/" + NAME:
                os.chmod(p, 0o644)
    return size


def _tar(members_root, files, out_name, extra=None):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as t:
        for rel in files:
            full = os.path.join(members_root, rel)
            ti = t.gettarinfo(full, "./" + rel if rel else ".")
            # Normalize Unix modes in the archive; chmod on Windows/NTFS is unreliable.
            if ti.isdir():
                ti.mode = 0o755
            elif ti.isfile():
                ti.mode = 0o755 if rel.replace(chr(92), "/") == "usr/bin/" + NAME else 0o644
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = int(os.environ.get("SOURCE_DATE_EPOCH", time.time()))
            if ti.isfile():
                with open(full, "rb") as fh:
                    t.addfile(ti, fh)
            else:
                t.addfile(ti)
        for name, data, mode in (extra or []):
            ti = tarfile.TarInfo("./" + name)
            ti.size, ti.mode, ti.mtime = len(data), mode, int(os.environ.get("SOURCE_DATE_EPOCH", time.time()))
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def build_deb(dist, tree):
    v = version()
    files, total = [""], 0
    for dp, dns, fs in os.walk(tree):
        dns.sort()
        for n in sorted(dns) + sorted(fs):
            p = os.path.join(dp, n)
            files.append(os.path.relpath(p, tree))
            if os.path.isfile(p):
                total += os.path.getsize(p)
    import hashlib
    md5 = "".join(f"{hashlib.md5(open(os.path.join(tree, f), 'rb').read()).hexdigest()}  {f}\n"
                  for f in files if f and os.path.isfile(os.path.join(tree, f)))
    desc = "\n".join(" " + (line or ".") for line in DESCRIPTION.splitlines())
    control = (f"Package: {NAME}\nVersion: {v}\nArchitecture: all\nMaintainer: {MAINTAINER}\n"
               f"Installed-Size: {(total + 1023) // 1024}\nDepends: {', '.join(DEB_DEPENDS)}\n"
               f"Recommends: {', '.join(DEB_RECOMMENDS)}\nSection: utils\nPriority: optional\n"
               f"Homepage: {HOMEPAGE}\nDescription: {SUMMARY}\n{desc}\n")
    postinst = ("#!/bin/sh\nset -e\nif command -v update-desktop-database >/dev/null 2>&1; then "
                "update-desktop-database -q /usr/share/applications || true; fi\n"
                "if command -v gtk-update-icon-cache >/dev/null 2>&1; then "
                "gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true; fi\n")
    ctrl = _tar(tree, [], "control.tar.gz", [("control", control.encode(), 0o644), ("md5sums", md5.encode(), 0o644),
                                             ("postinst", (postinst + MODPROBE).encode(), 0o755),
                                             ("postrm", postinst.encode(), 0o755)])
    data = _tar(tree, files, "data.tar.gz")
    out = os.path.join(dist, f"{NAME}_{v}_all.deb")

    def member(name, blob):
        hdr = f"{name:<16}{int(os.environ.get('SOURCE_DATE_EPOCH', time.time())):<12}{0:<6}{0:<6}{'100644':<8}{len(blob):<10}`\n"
        return hdr.encode() + blob + (b"\n" if len(blob) % 2 else b"")
    with open(out, "wb") as f:                   # a .deb is an ar archive: version, control, data
        f.write(b"!<arch>\n" + member("debian-binary", b"2.0\n") + member("control.tar.gz", ctrl)
                + member("data.tar.gz", data))
    return out


def build_rpm(dist, tree):
    v = version()
    rpmbuild = shutil.which("rpmbuild")
    if not rpmbuild:
        raise SystemExit("rpmbuild is missing (Ubuntu: sudo apt install rpm; Fedora: sudo dnf install rpm-build)")
    top = os.path.join(dist, "rpmbuild")
    shutil.rmtree(top, ignore_errors=True)
    for d in ("BUILD", "RPMS", "SPECS", "BUILDROOT"):
        os.makedirs(os.path.join(top, d))
    listing = []
    for dp, dns, fs in os.walk(tree):
        rel = "/" + os.path.relpath(dp, tree)
        if rel.startswith(APP_DIR) and rel == APP_DIR:
            listing.append(f"%dir {APP_DIR}")
        for f in sorted(fs):
            p = os.path.join(rel, f).replace("//", "/")
            if p.startswith(f"/usr/share/doc/{NAME}/"):
                listing.append(f"%doc {p}")
            else:
                listing.append(p)
        if rel.startswith(APP_DIR) and rel != APP_DIR:
            listing.append(f"%dir {rel}")
    spec = f"""Name: {NAME}
Version: {v}
Release: 1
Summary: {SUMMARY}
License: MIT
URL: {HOMEPAGE}
BuildArch: noarch
Requires: {', '.join(RPM_REQUIRES)}
{chr(10).join('Recommends: ' + r for r in RPM_RECOMMENDS)}
%global __os_install_post %{{nil}}
%global __brp_mangle_shebangs %{{nil}}
%global _build_id_links none

%description
{DESCRIPTION}

%install
mkdir -p %{{buildroot}}
cp -a {tree}/. %{{buildroot}}/

%files
{chr(10).join(listing)}

%post
update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || :
gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || :
{MODPROBE}
%postun
update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || :
"""
    spec_path = os.path.join(top, "SPECS", NAME + ".spec")
    with open(spec_path, "w") as f:
        f.write(spec)
    subprocess.run([rpmbuild, "-bb", "--quiet", "--define", f"_topdir {top}", "--define", "_binary_payload w9.gzdio",
                    spec_path], check=True)
    built = os.path.join(top, "RPMS", "noarch", f"{NAME}-{v}-1.noarch.rpm")
    out = os.path.join(dist, os.path.basename(built))
    shutil.move(built, out)
    shutil.rmtree(top, ignore_errors=True)
    return out


def main(argv):
    want = argv[1:] or ["deb", "rpm"]
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    tree = os.path.join(dist, "linux-root")
    stage(tree)
    for kind in want:
        print((build_deb if kind == "deb" else build_rpm)(dist, tree))
    shutil.rmtree(tree, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv)
