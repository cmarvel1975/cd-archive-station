"""Large downloads in parallel pieces, from every server that has the file.

archive.org keeps each item on two or three servers (two in the US, one in Canada). One HTTPS stream from one of
them runs at about 13-15 MB/s; four pieces at once run about twice as fast. fetch() splits the file into pieces
(16 MB by default) and keeps a few connections busy (4 by default, so archive.org is not hammered), each one
taking the next piece from whichever server is free. A server that fails is tried less and then dropped, and its
piece goes back in the queue. A piece is written only when the server says exactly which bytes it sent
(206 + Content-Range) and sends all of them.

Pieces already fetched are listed in <file>.part.json next to <file>.part, so a stopped or cut-off download
carries on with the missing pieces only. An old single-stream .part file (no list) counts for the whole pieces it
already holds. At the end the whole file must match the SHA-1 the source lists, or it is deleted.
"""
import hashlib
import json
import os
import threading
import time
import urllib.request

CHUNK = 16 << 20
CONNECTIONS = 4
SPLIT_AT = 64 << 20                  # below this one stream is as fast and simpler
MAX_FAILS = 3                        # a server that fails this many times in a row is dropped
BLOCK = 1 << 20


class NoRanges(RuntimeError):
    """No server would send part of the file: download it in one stream instead."""


class Stopped(RuntimeError):
    pass


def _open(req, timeout=120):
    return urllib.request.urlopen(req, timeout=timeout)


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(BLOCK), b""):
            h.update(b)
    return h.hexdigest()


def fetch(urls, out, size, sha1="", connections=None, chunk=None, progress=None, cancelled=None,
          opener=None, headers=None, timeout=120):
    """Download out (size bytes) from urls (the same file on each server) in pieces. Returns {"sources": {url:
    bytes}, "seconds"}. Raises NoRanges when no server sends pieces, RuntimeError("... stopped ...") on cancel."""
    opener = opener or _open
    connections, chunk = connections or CONNECTIONS, chunk or CHUNK
    size = int(size)
    if size <= 0 or not urls:
        raise NoRanges("size unknown")
    part, rec_path = out + ".part", out + ".part.json"
    pieces = [(a, min(size, a + chunk) - 1) for a in range(0, size, chunk)]
    done = set()
    try:
        rec = json.load(open(rec_path, encoding="utf-8"))
        if rec.get("size") == size and rec.get("chunk") == chunk and (rec.get("sha1") or "") == (sha1 or "") \
                and os.path.getsize(part) == size:
            done = {int(i) for i in rec.get("done", []) if 0 <= int(i) < len(pieces)}
    except (OSError, ValueError, TypeError):
        if os.path.isfile(part) and os.path.getsize(part) <= size:       # an old single-stream part file
            have = os.path.getsize(part)
            done = {i for i, (a, b) in enumerate(pieces) if b < have}
    with open(part, "r+b" if os.path.isfile(part) else "wb") as f:
        f.truncate(size)
    lock = threading.Lock()
    todo = [i for i in range(len(pieces)) if i not in done]
    src = [{"url": u, "fails": 0, "busy": 0, "bytes": 0, "ranges": True} for u in urls]
    state = {"got": sum(pieces[i][1] - pieces[i][0] + 1 for i in done), "flight": {}, "error": None, "last": 0.0,
             "shown": 0}
    t0 = time.monotonic()

    def save():
        tmp = rec_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fo:
            json.dump({"size": size, "chunk": chunk, "sha1": sha1 or "", "done": sorted(done)}, fo)
        os.replace(tmp, rec_path)

    def report(force=False):
        if not progress:
            return
        now = time.monotonic()
        n = state["got"] + sum(state["flight"].values())
        if (force or now - state["last"] >= 0.25) and n >= state["shown"]:
            state["last"], state["shown"] = now, n
            progress(n, size)

    def usable():
        return [s for s in src if s["ranges"] and s["fails"] < MAX_FAILS]

    def one(i, s):
        a, b = pieces[i]
        req = urllib.request.Request(s["url"], headers=dict(headers or {}, Range=f"bytes={a}-{b}"))
        with opener(req, timeout=timeout) as r:
            st = getattr(r, "status", None) or r.getcode()
            cr = (r.headers.get("Content-Range") or "") if r.headers else ""
            if st != 206:
                raise NoRanges(f"{s['url']} sent the whole file, not the piece")
            if not cr.startswith(f"bytes {a}-{b}/"):
                raise OSError(f"{s['url']} sent other bytes ({cr or 'no Content-Range'})")
            with open(part, "r+b") as fo:
                fo.seek(a)
                got = 0
                while got < b - a + 1:
                    if cancelled and cancelled():
                        raise Stopped()
                    buf = r.read(min(BLOCK, b - a + 1 - got))
                    if not buf:
                        break
                    fo.write(buf)
                    got += len(buf)
                    with lock:
                        state["flight"][i] = got
                        report()
            if got != b - a + 1:
                raise OSError(f"{s['url']} stopped {b - a + 1 - got} bytes short")
        return got

    def worker():
        while True:
            with lock:
                if state["error"] or not todo:
                    return
                good = usable()
                if not good:
                    if not any(s["ranges"] for s in src):
                        state["error"] = NoRanges("no server sends pieces")
                    elif not state["flight"]:
                        state["error"] = RuntimeError("every server failed")
                    if state["error"] or not state["flight"]:
                        return
                    i = None
                else:
                    i = todo.pop(0)
                    s = min(good, key=lambda x: (x["busy"], x["fails"]))
                    s["busy"] += 1
                    state["flight"][i] = 0
            if i is None:                                    # wait for a busy server to free up or fail
                time.sleep(0.05)
                continue
            try:
                n = one(i, s)
                with lock:
                    s["bytes"] += n
                    s["fails"] = 0
                    done.add(i)
                    state["got"] += n
                    state["flight"].pop(i, None)
                    save()
                    report()
            except Stopped:
                with lock:
                    state["flight"].pop(i, None)
                    todo.insert(0, i)
                    state["error"] = state["error"] or Stopped()
            except NoRanges:
                with lock:
                    s["ranges"] = False
                    state["flight"].pop(i, None)
                    todo.insert(0, i)
            except Exception:                            # noqa: BLE001  this server failed this piece: try another
                with lock:
                    s["fails"] += 1
                    state["flight"].pop(i, None)
                    todo.insert(0, i)
            finally:
                with lock:
                    s["busy"] -= 1

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, min(connections, len(todo))))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with lock:
        save()
    err = state["error"]
    if isinstance(err, Stopped):
        raise RuntimeError("Download stopped. Press Download again to carry on where it stopped.")
    if isinstance(err, NoRanges) and not done:
        raise err
    if len(done) < len(pieces):
        raise RuntimeError(f"{os.path.basename(out)}: no server would send the rest ({len(pieces) - len(done)} of "
                           f"{len(pieces)} pieces missing). Press Download again to carry on later.")
    report(force=True)
    if sha1 and _sha1(part) != sha1.lower():
        for p in (part, rec_path):
            try:
                os.remove(p)
            except OSError:
                pass
        raise RuntimeError(f"{os.path.basename(out)} does not match the SHA-1 its source lists for it, so it was deleted.")
    os.replace(part, out)
    try:
        os.remove(rec_path)
    except OSError:
        pass
    return {"sources": {s["url"]: s["bytes"] for s in src}, "seconds": round(time.monotonic() - t0, 1)}
