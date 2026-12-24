"""Live list of download connections, for the Downloads page: one row per open connection (which server, which
file or piece, connecting / downloading / done / dropped / failed, speed, bytes) plus a short log of connects,
finishes, drops and retries, the way classic download managers show them. Thread-safe; standard library only."""
import collections
import threading
import time
import urllib.parse

LINGER = 4.0         # seconds a finished or failed row stays on the list
STALL = 5.0          # seconds without data before a downloading row shows as stalled
KEEP = 40            # log lines kept
STATES = ("connecting", "downloading", "stalled", "done", "dropped", "failed")


def host(url):
    try:
        return urllib.parse.urlsplit(url or "").hostname or "archive.org"
    except ValueError:
        return "archive.org"


class Board:
    def __init__(self, clock=None, keep=KEEP):
        self.clock = clock or time.time
        self.lock = threading.Lock()
        self.rows = {}
        self.log = collections.deque(maxlen=keep)
        self.n = 0

    def _say(self, text):
        self.log.append({"t": self.clock(), "text": text})

    def open(self, url, file, size, piece=""):
        """A new connection to url for file (or one piece of it). Returns its id."""
        with self.lock:
            self.n += 1
            now = self.clock()
            self.rows[self.n] = {"id": self.n, "server": host(url), "file": file, "piece": piece or "",
                                 "size": int(size or 0), "got": 0, "state": "connecting", "speed": 0.0,
                                 "since": now, "last_t": now, "last_got": 0, "ended": None, "note": ""}
            self._say(f"Connecting to {host(url)} for {file}" + (f" (piece {piece})" if piece else ""))
            return self.n

    def connected(self, cid, url=None):
        """The server answered (url: where a redirect ended up)."""
        with self.lock:
            r = self.rows.get(cid)
            if not r:
                return
            if url:
                r["server"] = host(url)
            r["state"], r["last_t"] = "downloading", self.clock()

    def got(self, cid, n):
        """n bytes of this connection's file or piece are in."""
        with self.lock:
            r = self.rows.get(cid)
            if not r or r["ended"]:
                return
            now = self.clock()
            r["got"] = int(n)
            if r["state"] in ("connecting", "stalled"):
                r["state"] = "downloading"
            dt = now - r["last_t"]
            if dt >= 0.5:
                rate = max(0, r["got"] - r["last_got"]) / dt
                r["speed"] = rate if not r["speed"] else (r["speed"] + rate) / 2
                r["last_t"], r["last_got"] = now, r["got"]

    def close(self, cid, state="done", note=""):
        """The connection ended: done, dropped (another server was faster) or failed (note says why)."""
        with self.lock:
            r = self.rows.get(cid)
            if not r or r["ended"]:
                return
            r["state"], r["note"], r["speed"], r["ended"] = state, str(note or "")[:160], 0.0, self.clock()
            what = r["file"] + (f" (piece {r['piece']})" if r["piece"] else "")
            if state == "done":
                self._say(f"Finished {what} from {r['server']}")
            elif state == "dropped":
                self._say(f"Dropped {r['server']} for {what}" + (f": {r['note']}" if r["note"] else ""))
            else:
                self._say(f"Lost {r['server']} on {what}" + (f": {r['note']}" if r["note"] else ""))

    def note(self, text):
        with self.lock:
            self._say(str(text)[:200])

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.log.clear()

    def snapshot(self):
        with self.lock:
            now = self.clock()
            for k in [k for k, r in self.rows.items() if r["ended"] and now - r["ended"] > LINGER]:
                del self.rows[k]
            conns = []
            for k in sorted(self.rows):
                r = self.rows[k]
                row = {x: r[x] for x in ("id", "server", "file", "piece", "size", "got", "state", "note")}
                row["speed"] = round(r["speed"])
                row["seconds"] = round(now - r["since"], 1)
                if r["state"] == "downloading" and now - r["last_t"] > STALL:
                    row["state"], row["speed"] = "stalled", 0
                conns.append(row)
            running = [c for c in conns if c["state"] in ("connecting", "downloading", "stalled")]
            return {"conns": conns, "log": list(self.log), "running": len(running),
                    "speed": sum(c["speed"] for c in running)}


class _NoBoard:
    """Stands in when nobody watches: every call does nothing."""
    def open(self, *a, **k):
        return None

    def connected(self, *a, **k):
        pass

    got = close = note = clear = connected

    def snapshot(self):
        return {"conns": [], "log": [], "running": 0, "speed": 0}


NOBOARD = _NoBoard()
BOARD = Board()
