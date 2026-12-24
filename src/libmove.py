"""Rename a game in the library, or move one disc into another game.

A disc lives in <library>/<copy>/<Game>/Disc_NN (copy = original, fixed, patched, files) and its image files are
named <Game>_Disc_NN.*. Moving a disc renames the folder and those files, rewrites the names inside the cue sheet,
dat, hash list, read report and read_result.json, and moves the disc's inventory row. Files copied off the disc
(the "files" copy) and read logs are history and never change.

Windows treats MAFIA and Mafia as the same folder, so every move goes through a temporary name."""
import csv
import json
import os
import re
import secrets
import hostos
import shutil

COPIES = ("original", "fixed", "patched", "files")
GAME_SIDE = ("play", "patches", "music")   # per-game folders outside the copies: installed game, patches, FLAC music
DISC_SIDE = ("music",)                     # per-disc folders among them (music/<Game>/Disc_NN)
TEXT_EXT = (".cue", ".dat", ".txt", ".md", ".json")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{0,99}")


class MoveError(ValueError):
    pass


def _check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise MoveError(f"{name!r} can't be used as a game folder name (letters, digits, _ and - only)")


def _check_disc(n):
    if not isinstance(n, int) or not 1 <= n <= 99:
        raise MoveError(f"disc number {n!r} must be 1 to 99")


def _inv_path(lib):
    return os.path.join(lib, "INVENTORY.csv")


def _read_inv(lib):
    p = _inv_path(lib)
    if not os.path.exists(p):
        return [], []
    with open(p, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def _write_inv(lib, fields, rs):
    p = _inv_path(lib)
    tmp = p + ".moving"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rs)
    os.replace(tmp, p)


def _is_row(r, pkg, n):
    return r.get("software_package", "").lower() == pkg.lower() and str(r.get("disc_number", "")).strip() == str(n)


def _state_path(lib, pkg):
    return os.path.join(lib, "original", pkg, ".package_state.json")


def _read_state(lib, pkg):
    try:
        return json.load(open(_state_path(lib, pkg), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_state(lib, pkg, title):
    if not os.path.isdir(os.path.join(lib, "original", pkg)):
        return
    st = _read_state(lib, pkg) or {"status": "IN_PROGRESS"}
    st["title"] = title
    json.dump(st, open(_state_path(lib, pkg), "w", encoding="utf-8"))


def _rename(src, dst):
    """Rename through a temporary name in the same folder, so a change of letter case works on Windows."""
    tmp = os.path.join(os.path.dirname(src), "_moving_" + secrets.token_hex(4))
    os.rename(src, tmp)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(tmp, dst)


def _rewrite(path, pairs):
    if not path.lower().endswith(TEXT_EXT) or os.path.getsize(path) > (4 << 20):
        return
    try:
        raw = open(path, "rb").read()
        txt = raw.decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError:
        txt, enc = raw.decode("latin-1"), "latin-1"
    new = txt
    for a, b in pairs:
        new = new.replace(a, b)
    if new != txt:
        open(path, "wb").write(new.encode(enc))


def _disc_folders(lib, pkg_dir, n):
    nn = f"Disc_{n:02d}"
    return [c for c in COPIES if os.path.isdir(os.path.join(lib, c, pkg_dir, nn))]


def _move_cover(lib, src, dst):
    for kind in ("games",):
        s, d = os.path.join(lib, "artwork", kind, src), os.path.join(lib, "artwork", kind, dst)
        if os.path.isdir(s) and (not os.path.exists(d) or s.lower() == d.lower()):
            _rename(s, d)


def move_disc(lib, src, n, dst, m, title=None, _src_dir=None):
    """Move disc n of game src to disc m of game dst (made if missing). Returns the list of copies moved."""
    for x in (src, dst):
        _check_name(x)
    _check_disc(n)
    _check_disc(m)
    src_dir = _src_dir or src
    fields, rs = _read_inv(lib)
    row = next((r for r in rs if _is_row(r, src, n)), None)
    copies = _disc_folders(lib, src_dir, n)
    if not copies and row is None:
        raise MoveError(f"disc {n} of {src} isn't in the library")
    same = src.lower() == dst.lower() and n == m
    if not same or _src_dir is None:
        if not same:
            taken = [c for c in COPIES if os.path.exists(os.path.join(lib, c, dst, f"Disc_{m:02d}"))]
            if taken or any(_is_row(r, dst, m) for r in rs if r is not row):
                raise MoveError(f"{dst} already has a disc {m}: choose another disc number")
    if title is None:
        st = _read_state(lib, dst) if os.path.isdir(os.path.join(lib, "original", dst)) and not same else None
        drow = next((r for r in rs if r.get("software_package", "").lower() == dst.lower() and r is not row), None)
        title = (st or {}).get("title") or (drow or {}).get("title") or (row or {}).get("title") or dst
    old_base, new_base = f"{src}_Disc_{n:02d}", f"{dst}_Disc_{m:02d}"
    for c in copies:
        sd = os.path.join(lib, c, src_dir, f"Disc_{n:02d}")
        dd = os.path.join(lib, c, dst, f"Disc_{m:02d}")
        _rename(sd, dd)
        if c != "files":                      # files copied off the disc stay exactly as they were
            old_path = os.path.join(lib, c, src, f"Disc_{n:02d}")
            pairs = [(old_path.replace("\\", "\\\\"), dd.replace("\\", "\\\\")), (old_path, dd), (old_base, new_base)]
            for f in sorted(os.listdir(dd)):
                p = os.path.join(dd, f)
                if not os.path.isfile(p):
                    continue
                if f.startswith((old_base + ".", old_base + " (", old_base + "_")):
                    q = os.path.join(dd, new_base + f[len(old_base):])
                    os.rename(p, q)
                    p = q
                if not f.endswith(".jsonl") and not f.endswith(".log"):
                    _rewrite(p, pairs)
        # package-level files that belong to this disc (e.g. Disc_01_SALVAGE_REPORT.md)
        pd = os.path.join(lib, c, src_dir)
        for f in os.listdir(pd):
            if f.startswith(f"Disc_{n:02d}_") and os.path.isfile(os.path.join(pd, f)):
                os.rename(os.path.join(pd, f), os.path.join(lib, c, dst, f"Disc_{m:02d}_" + f[8:]))
        if _src_dir is None:
            _drop_empty_game(os.path.join(lib, c, src))
    if row is not None:
        row["software_package"], row["disc_number"], row["title"] = dst, str(m), title
        for k in ("image_filename", "files_copy"):
            if row.get(k):
                row[k] = row[k].replace(old_base, new_base).replace(
                    os.path.join("", src, f"Disc_{n:02d}"), os.path.join("", dst, f"Disc_{m:02d}"))
        _write_inv(lib, fields, rs)
    _write_state(lib, dst, title)
    _move_side(lib, DISC_SIDE, src, dst, f"Disc_{n:02d}", f"Disc_{m:02d}")
    if _src_dir is None and not any(os.path.isdir(os.path.join(lib, c, src)) for c in COPIES):
        _move_cover(lib, src, dst)
    return copies


SIDE_ERRORS = []                              # side folders that could not follow (a file was open): told to the user


def _move_side(lib, sides, src, dst, sub_src="", sub_dst=""):
    """Move per-game or per-disc folders outside the copies after the disc or game itself has moved. Never over a
    folder the target already has; a folder that can't be moved (a player has a file open) stays where it is and
    is listed in SIDE_ERRORS, the move itself is not undone."""
    for side in sides:
        sd = os.path.join(lib, side, src, sub_src)
        dd = os.path.join(lib, side, dst, sub_dst)
        if not os.path.isdir(sd) or (os.path.exists(dd) and sd.lower() != dd.lower()) or sd == dd:
            continue
        try:
            _rename(sd.rstrip("\\/"), dd.rstrip("\\/"))
        except OSError as e:
            SIDE_ERRORS.append(f"{side}{os.sep}{src}{os.sep + sub_src if sub_src else ''} stayed where it was ({e})")
            continue
        pd = os.path.join(lib, side, src)
        if sub_src and os.path.isdir(pd) and not os.listdir(pd):
            os.rmdir(pd)


def _drop_empty_game(pd):
    """Remove a game folder that no longer holds any disc (only its own summary files are left)."""
    if not os.path.isdir(pd):
        return
    left = os.listdir(pd)
    if any(x.startswith("Disc_") for x in left):
        return
    for x in left:
        if x in (".package_state.json", "SOFTWARE_METADATA.md"):
            os.remove(os.path.join(pd, x))
    if not os.listdir(pd):
        os.rmdir(pd)


def rename_game(lib, src, dst, title):
    """Give game src a new folder name dst (may differ only in letter case) and a new title."""
    _check_name(src)
    _check_name(dst)
    title = (title or "").strip() or dst
    fields, rs = _read_inv(lib)
    present = [c for c in COPIES if os.path.isdir(os.path.join(lib, c, src))]
    if not present and not any(r.get("software_package", "").lower() == src.lower() for r in rs):
        raise MoveError(f"{src} isn't in the library")
    if src.lower() != dst.lower():
        if any(os.path.exists(os.path.join(lib, c, dst)) for c in COPIES) or \
                any(r.get("software_package", "").lower() == dst.lower() for r in rs):
            raise MoveError(f"there is already a game called {dst}: move its discs one by one instead")
    if src == dst:
        for r in rs:
            if r.get("software_package") == src:
                r["title"] = title
        if rs:
            _write_inv(lib, fields, rs)
        _write_state(lib, dst, title)
        return
    discs = {int(r["disc_number"]) for r in rs if r.get("software_package", "").lower() == src.lower()
             and str(r.get("disc_number", "")).isdigit()}
    tok = "_moving_" + secrets.token_hex(4)
    for c in present:
        pd = os.path.join(lib, c, src)
        discs |= {int(x[5:]) for x in os.listdir(pd) if re.fullmatch(r"Disc_\d\d", x)}
        os.rename(pd, os.path.join(lib, c, tok))
    for n in sorted(discs):
        move_disc(lib, src, n, dst, n, title, _src_dir=tok)
    for c in present:
        td, dd = os.path.join(lib, c, tok), os.path.join(lib, c, dst)
        os.makedirs(dd, exist_ok=True)
        for x in os.listdir(td):
            # the game's own summary files win over the ones the disc moves just wrote (status, closed date);
            # os.replace overwrites on Windows too, where os.rename refuses an existing target
            src_p, dst_p = os.path.join(td, x), os.path.join(dd, x)
            if os.path.isdir(src_p) and os.path.isdir(dst_p):
                shutil.copytree(src_p, dst_p, dirs_exist_ok=True)
                hostos.rmtree(src_p)
            else:
                os.replace(src_p, dst_p)
        os.rmdir(td)
    fields, rs = _read_inv(lib)
    for r in rs:
        if r.get("software_package") == dst:
            r["title"] = title
    if rs:
        _write_inv(lib, fields, rs)
    _write_state(lib, dst, title)
    _move_cover(lib, src, dst)
    _move_side(lib, GAME_SIDE, src, dst)
