"""Copy-protection scan of a saved disc image with BinaryObjectScanner's ProtectionScan.

BinaryObjectScanner (https://github.com/SabreTools/BinaryObjectScanner, MIT licence) is the scanner the
redump.org front-end MPF uses for a submission's "Copy Protection" field. It checks file *contents*
(executable signatures, version strings) and file *paths*, for 150+ protections, packers and installers:
SafeDisc with its version, SecuROM, StarForce, LaserLock, CD-Cops, TAGES, Cactus Data Shield and more.

Our own check (deepread.detect_protection) only looks at a few marker file names, and it runs *before* the read
because it decides which sectors to skip. This scan runs *after* the read, on the saved ISO, never on the drive:
  1. the ISO's file tree is staged in a temporary folder: every file up to STAGE_MAX bytes and every program
     file (EXE, DLL, SYS, ...) in full, bigger data files as empty stand-ins (their names still count)
  2. ProtectionScan runs on that folder (in its own working folder: it writes protection-*.txt there)
  3. its "<file>: <protection>, <protection>" lines are parsed into {file: [names]} and a short list of names

ProtectionScan is a separate program run by the app; nothing of its code is copied into ours.
A scan never fails or changes a read: any problem is reported as "not scanned" with the reason.
"""
import os
import re
import hostos
import shutil
import subprocess
import tempfile

import iso9660

STAGE_MAX = 32 * 1024 * 1024          # data files bigger than this are staged empty (names only)
PROGRAM_EXT = {".exe", ".dll", ".sys", ".drv", ".vxd", ".ocx", ".cpl", ".scr", ".icd", ".com", ".386", ".dat",
               ".tmp", ".bin", ".016", ".256", ".mod", ".ax", ".so", ".dylib", ".app"}
TIMEOUT_S = 900
# Names ProtectionScan reports that are installers or packers, not copy protection: shown apart, so the report's
# "Copy protection" line only names real protection.
NOT_PROTECTION = re.compile(r"(?i)^(InstallShield|Inno Setup|Wise Installation|NSIS|Nullsoft|Setup Factory|"
                            r"Microsoft CAB|UPX|PKZIP|7-Zip|RAR|WinZip|Gentee|Ghost Installer|ASPack|PECompact|"
                            r"Petite|MPRESS|Smart Install Maker|Advanced Installer|InstallAnywhere|CExe|"
                            r"Embedded|Intel Installation|Microsoft Installer|Generic|NeoLite|Shrinker|EXE Stealth|"
                            r"dotFuscator|\.NET Reactor|Armadillo)")


def stage_tree(iso, dest, progress=None):
    """Copy the image's file tree into dest for scanning. Returns (files staged in full, files staged empty)."""
    full = empty = 0
    with iso9660.Image(iso) as img:
        ents = [e for e in iso9660.walk(img, names="best") if not e["dir"]]
        for k, e in enumerate(ents):
            rel = [p for p in e["path"].strip("\\").split("\\") if p not in ("", ".", "..")]
            if not rel:
                continue
            p = os.path.join(dest, *[re.sub(r'[<>:"/|?*\x00-\x1f]', "_", x) for x in rel])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            whole = e["size"] <= STAGE_MAX or os.path.splitext(p)[1].lower() in PROGRAM_EXT
            with open(p, "wb") as fo:
                if whole:
                    left, lba = e["size"], e["lba"]
                    while left > 0:
                        n = min(left, 2048 * 64)
                        fo.write(img.read(lba, n)[:n])
                        lba += (n + 2047) // 2048
                        left -= n
            full += whole
            empty += not whole
            if progress and k % 200 == 0:
                progress(f"Preparing the copy-protection scan: {k:,} of {len(ents):,} files")
    return full, empty


def parse(text, root):
    """ProtectionScan's console output -> {path relative to root: [names]}. Progress lines
    ("12.50%: file - name") and "No protections found" lines are ignored."""
    root = os.path.normcase(os.path.normpath(root))
    out = {}
    for ln in (text or "").splitlines():
        ln = ln.rstrip()
        if not ln or re.match(r"^(-->\s*)*\d+(\.\d+)?%:", ln) or ln.startswith("No protections found"):
            continue
        norm = os.path.normcase(ln)
        if not norm.startswith(root):
            continue
        rest = ln[len(root):]
        if ": " not in rest:
            continue
        path, names = rest.split(": ", 1)
        found = [n.strip() for n in names.split(", ") if n.strip()]
        if found:
            out[path.strip("\\/").replace("/", "\\") or os.path.basename(root)] = found
    return out


def summarize(per_file):
    """{file: [names]} -> (protections, other): unique names, real protection first, packers/installers apart."""
    prot, other = [], []
    for names in per_file.values():
        for n in names:
            lst = other if NOT_PROTECTION.match(n) else prot
            if n not in lst:
                lst.append(n)
    return sorted(prot), sorted(other)


def scan(iso, exe, progress=None, run=subprocess.run):
    """Scan a saved ISO. Returns {"scanned": bool, "protections": [...], "other": [...], "files": {...},
    "staged": n, "note": str}."""
    say = progress or (lambda m: None)
    if not iso or not os.path.exists(iso):
        return {"scanned": False, "note": "no ISO to scan (the disc has no data track first)"}
    work = tempfile.mkdtemp(prefix="cdas-protscan-")
    try:
        tree = os.path.join(work, "disc")
        os.makedirs(tree)
        full, empty = stage_tree(iso, tree, say)
        say(f"Scanning {full + empty:,} files for copy protection (BinaryObjectScanner)")
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
        r = run([exe, tree], cwd=work, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S, **kw)
        files = parse(r.stdout, tree)
        prot, other = summarize(files)
        if prot:
            note = "copy protection found by BinaryObjectScanner: " + ", ".join(prot)
        else:
            note = "BinaryObjectScanner found no copy protection"
        return {"scanned": True, "protections": prot, "other": other, "files": files,
                "staged": full + empty, "staged_empty": empty, "exit": r.returncode, "note": note}
    except subprocess.TimeoutExpired:
        return {"scanned": False, "note": f"copy-protection scan stopped after {TIMEOUT_S // 60} minutes"}
    except Exception as e:                       # noqa: BLE001  a scan never breaks a read
        return {"scanned": False, "note": f"copy-protection scan not run: {e}"}
    finally:
        hostos.rmtree(work, ignore_errors=True)
