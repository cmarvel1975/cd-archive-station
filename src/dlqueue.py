"""Download queue for Internet Archive Search.

One download runs at a time; every other press of Download waits its turn in order. The list is kept in a small
JSON file, so it survives closing the app or an update: a download that was running waits again at the front and
carries on from its .part file. Finished entries stay on the list (newest KEEP_FINISHED) until Clear finished.

Each entry: {qid, item, kind, name, title, number, size, state, message, added, ended, package, library}.
state is one of waiting, running, done, error, stopped.
"""
import json
import os
import threading
import time
import uuid

KINDS = ("disc", "book", "video", "album", "collection")
ACTIVE = ("waiting", "running")
FINISHED = ("done", "error", "stopped")
KEEP_FINISHED = 30


class Queue:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.jobs = self._load()

    # ------------------------------------------------------------------ file
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                jobs = [j for j in json.load(f).get("jobs", []) if isinstance(j, dict) and j.get("qid")]
        except (OSError, ValueError, AttributeError):
            return []
        for j in jobs:
            if j.get("state") == "running":                 # the app closed mid-download: carry on first
                j.update(state="waiting", message="Carries on where it stopped")
        jobs.sort(key=lambda j: 0 if j.get("message") == "Carries on where it stopped" else 1)
        return jobs

    def _save(self):
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"jobs": self.jobs}, f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass                                           # a read-only folder: the queue still works until a restart

    def _get(self, qid):
        j = next((j for j in self.jobs if j["qid"] == qid), None)
        if j is None:
            raise ValueError("That download is not on the list any more.")
        return j

    # ------------------------------------------------------------------ changes
    def add(self, job):
        kind, item, name = job.get("kind"), str(job.get("item") or ""), str(job.get("name") or "")
        if kind not in KINDS or not item or not name:
            raise ValueError("That is not something Internet Archive Search can download.")
        with self.lock:
            if any(j["item"] == item and j["kind"] == kind and j["name"] == name and j["state"] in ACTIVE for j in self.jobs):
                raise ValueError(f"{name} is already in the download queue.")
            e = {"qid": uuid.uuid4().hex[:12], "item": item, "kind": kind, "name": name,
                 "title": str(job.get("title") or name)[:80], "number": int(job.get("number") or 1),
                 "size": int(job.get("size") or 0), "state": "waiting", "message": "Waiting its turn",
                 "added": time.strftime("%Y-%m-%d %H:%M"), "ended": "", "package": "", "library": "",
                 "folder": str(job.get("folder") or "")[:40]}
            self.jobs.append(e)
            self._save()
            return dict(e)

    def next(self):
        """Start the first waiting job, or None if one is running already or nothing waits."""
        with self.lock:
            if any(j["state"] == "running" for j in self.jobs):
                return None
            j = next((j for j in self.jobs if j["state"] == "waiting"), None)
            if j is None:
                return None
            j.update(state="running", message="Starting…")
            self._save()
            return dict(j)

    def finish(self, qid, state, message, **extra):
        if state not in FINISHED:
            raise ValueError(state)
        with self.lock:
            j = self._get(qid)
            j.update(state=state, message=str(message)[:400], ended=time.strftime("%Y-%m-%d %H:%M"),
                     **{k: v for k, v in extra.items() if k in ("package", "library", "tries")})
            done = [x for x in self.jobs if x["state"] in FINISHED]
            for old in done[:max(0, len(done) - KEEP_FINISHED)]:
                self.jobs.remove(old)
            self._save()

    def remove(self, qid):
        with self.lock:
            j = self._get(qid)
            if j["state"] == "running":
                raise ValueError("That download is running. Stop it first.")
            self.jobs.remove(j)
            self._save()

    def move(self, qid, delta):
        """Move a waiting job up (negative) or down among the waiting jobs."""
        with self.lock:
            j = self._get(qid)
            if j["state"] != "waiting":
                raise ValueError("Only a download that is waiting can be moved.")
            waiting = [x for x in self.jobs if x["state"] == "waiting"]
            slots = [self.jobs.index(x) for x in waiting]
            waiting.remove(j)
            waiting.insert(max(0, min(len(waiting), slots.index(self.jobs.index(j)) + int(delta))), j)
            for i, x in zip(slots, waiting):
                self.jobs[i] = x
            self._save()

    def retry(self, qid, by_hand=False):
        with self.lock:
            j = self._get(qid)
            if j["state"] not in ("error", "stopped"):
                raise ValueError("Only a stopped or failed download can be tried again.")
            if any(x is not j and x["item"] == j["item"] and x["kind"] == j["kind"] and x["name"] == j["name"]
                   and x["state"] in ACTIVE for x in self.jobs):
                raise ValueError(f"{j['name']} is already in the download queue.")
            j.update(state="waiting", message="Waiting its turn", ended="", **({"tries": 0} if by_hand else {}))
            self._save()

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["state"] in ACTIVE]
            self._save()

    # ------------------------------------------------------------------ reading
    def list(self):
        with self.lock:
            return [dict(j) for j in self.jobs]

    def queued(self):
        """{(item, kind, name): state} for every file waiting or running."""
        with self.lock:
            return {(j["item"], j["kind"], j["name"]): j["state"] for j in self.jobs if j["state"] in ACTIVE}

    def counts(self):
        with self.lock:
            return {s: sum(1 for j in self.jobs if j["state"] == s) for s in ("waiting", "running", "done", "error", "stopped")}
