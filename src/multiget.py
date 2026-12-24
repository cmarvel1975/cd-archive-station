"""Large downloads in parallel pieces, from every server that has the file.

archive.org keeps each item on two or three servers (two in the US, one in Canada), and their speeds differ a lot
(measured 12-23: 19.5, 8 and 0.5 MB/s for the same file). fetch() splits the file into pieces
(16 MB by default) and keeps up to 8 connections busy, never more than 4 to one server, each one
taking the next piece from whichever server is free. A server that fails is tried less and then dropped, and its
piece goes back in the queue. A server at under a quarter of the fastest one's speed gets no new pieces, and at the
end a piece still coming from a slow server is fetched again from a free one (the first copy to finish counts). A
piece is written only when the server says exactly which bytes it sent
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

import dlconns

CHUNK = 16 << 20
CONNECTIONS = 8                      # measured 12-23 on the Fedora PC: 1 stream 5.9, 4 at once 13.8, 8 at once 22.4 MB/s
PER_SERVER = 4                       # never more than this many at once to one server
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
          opener=None, headers=None, timeout=120, board=None, name=""):
    """Download out (size bytes) from urls (the same file on each server) in pieces. Returns {"sources": {url:
    bytes}, "seconds"}. Raises NoRanges when no server sends pieces, RuntimeError("... stopped ...") on cancel."""
    opener = opener or _open
    board, name = board or dlconns.NOBOARD, name or os.path.basename(out)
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
    src = [{"n": k, "url": u, "fails": 0, "busy": 0, "bytes": 0, "ranges": True, "rate": None} for k, u in enumerate(urls)]
    state = {"got": sum(pieces[i][1] - pieces[i][0] + 1 for i in done), "flight": {}, "error": None, "last": 0.0,
             "shown": 0}
    dup = set()                          # pieces fetched twice at the end (the slower copy is dropped)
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
        per = {}
        for (i, _), g in state["flight"].items():
            if i not in done:
                per[i] = max(per.get(i, 0), g)
        n = state["got"] + sum(per.values())
        if (force or now - state["last"] >= 0.25) and n >= state["shown"]:
            state["last"], state["shown"] = now, n
            progress(n, size)

    def usable():
        """Servers that still work, leaving out one that runs at under a quarter of the best one's speed."""
        ok = [x for x in src if x["ranges"] and x["fails"] < MAX_FAILS]
        best = max((x["rate"] for x in ok if x["rate"]), default=0)
        return [x for x in ok if not x["rate"] or x["rate"] >= best / 4]

    class Superseded(Exception):
        pass

    finished = set()                     # pieces whose board row already says done

    def one(i, s):
        a, b = pieces[i]
        cid = board.open(s["url"], name, b - a + 1, piece=f"{i + 1} of {len(pieces)}")
        try:
            got, dt = one_piece(i, s, a, b, cid)
        except Superseded:
            board.close(cid, "dropped", "another server sent this piece first")
            raise
        except Stopped:
            board.close(cid, "dropped", "stopped")
            raise
        except Exception as e:                           # noqa: BLE001  shown, then handled by the worker
            board.close(cid, "failed", e)
            raise
        with lock:                                       # two copies of a last piece can both finish: only the first counts
            first = i not in finished
            finished.add(i)
        board.close(cid, "done") if first else board.close(cid, "dropped", "another server sent this piece first")
        return got, dt

    def one_piece(i, s, a, b, cid):
        req = urllib.request.Request(s["url"], headers=dict(headers or {}, Range=f"bytes={a}-{b}"))
        t = time.monotonic()
        with opener(req, timeout=timeout) as r:
            board.connected(cid, getattr(r, "geturl", lambda: None)())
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
                    if i in done:                          # the other copy of this piece won
                        raise Superseded()
                    buf = r.read(min(BLOCK, b - a + 1 - got))
                    if not buf:
                        break
                    fo.write(buf)
                    got += len(buf)
                    board.got(cid, got)
                    with lock:
                        state["flight"][(i, s["n"])] = got
                        report()
            if got != b - a + 1:
                raise OSError(f"{s['url']} stopped {b - a + 1 - got} bytes short")
        return got, time.monotonic() - t

    def take():
        """Next (piece, server) under the lock, or (None, None) to wait."""
        good = usable()
        if not good:
            if not any(x["ranges"] for x in src):
                state["error"] = NoRanges("no server sends pieces")
            elif not state["flight"]:
                state["error"] = RuntimeError("every server failed")
            return None, None
        free = [x for x in good if x["busy"] < PER_SERVER]
        if todo:
            if not free:
                return None, None
            return todo.pop(0), min(free, key=lambda x: (x["busy"], x["fails"]))
        for (i, k) in list(state["flight"]):              # the end: fetch a slow piece again from a free server
            if i in done or i in dup:
                continue
            free = [x for x in good if x["n"] != k and x["busy"] == 0]
            if free:
                dup.add(i)
                return i, max(free, key=lambda x: x["rate"] or 0)
        return None, None

    def worker():
        while True:
            with lock:
                if state["error"] or len(done) == len(pieces):
                    return
                i, s = take()
                if i is not None:
                    s["busy"] += 1
                    state["flight"][(i, s["n"])] = 0
                elif state["error"] or (not todo and not state["flight"]):
                    return
            if i is None:                                    # wait for a busy server to free up or fail
                time.sleep(0.05)
                continue
            try:
                n, dt = one(i, s)
                with lock:
                    s["fails"] = 0
                    r = n / max(dt, 1e-3)
                    s["rate"] = r if not s["rate"] else (s["rate"] + r) / 2
                    if i not in done:
                        s["bytes"] += n
                        done.add(i)
                        state["got"] += n
                        save()
                    report()
            except Superseded:
                pass
            except Stopped:
                with lock:
                    state["error"] = state["error"] or Stopped()
            except Exception as e:                       # noqa: BLE001  this server failed this piece: try another
                with lock:
                    if isinstance(e, NoRanges):
                        s["ranges"] = False
                    else:
                        s["fails"] += 1
                    others = [k for (j, k) in state["flight"] if j == i and k != s["n"]]
                    if i not in done and not others and i not in todo:
                        todo.insert(0, i)
                    dup.discard(i)
            finally:
                with lock:
                    s["busy"] -= 1
                    state["flight"].pop((i, s["n"]), None)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, min(connections, len(todo) or 1)))]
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
