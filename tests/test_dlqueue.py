"""Download queue for Internet Archive Search (src/dlqueue.py): one download at a time, the rest wait in order."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import dlqueue  # noqa: E402


def job(name, item="Some_Item", kind="disc"):
    return {"item": item, "kind": kind, "name": name, "title": name.split(".")[0], "number": 1, "size": 100}


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "download_queue.json")
        self.q = dlqueue.Queue(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def names(self, state=None):
        return [j["name"] for j in self.q.list() if state is None or j["state"] == state]

    def test_jobs_run_one_at_a_time_in_the_order_they_were_added(self):
        for n in ("a.iso", "b.iso", "c.iso"):
            self.q.add(job(n))
        first = self.q.next()
        self.assertEqual(first["name"], "a.iso")
        self.assertEqual(first["state"], "running")
        self.assertIsNone(self.q.next(), "a second job must not start while one runs")
        self.q.finish(first["qid"], "done", "In your Disc Library")
        self.assertEqual(self.q.next()["name"], "b.iso")

    def test_the_same_file_cannot_wait_twice(self):
        self.q.add(job("a.iso"))
        with self.assertRaisesRegex(ValueError, "already in the download queue"):
            self.q.add(job("a.iso"))
        self.q.add(job("a.iso", item="Other_Item"))          # same name in another item is another file
        self.assertEqual(len(self.q.list()), 2)

    def test_a_finished_file_can_be_queued_again(self):
        j = self.q.add(job("a.iso"))
        self.q.next()
        self.q.finish(j["qid"], "error", "archive.org did not answer")
        self.q.add(job("a.iso"))
        self.assertEqual(self.names("waiting"), ["a.iso"])

    def test_the_queue_survives_a_restart_and_a_running_job_waits_again_first(self):
        for n in ("a.iso", "b.iso"):
            self.q.add(job(n))
        self.q.next()
        again = dlqueue.Queue(self.path)
        self.assertEqual([(j["name"], j["state"]) for j in again.list()], [("a.iso", "waiting"), ("b.iso", "waiting")])
        self.assertEqual(again.next()["name"], "a.iso", "the interrupted download carries on first")

    def test_a_damaged_queue_file_starts_an_empty_queue(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertEqual(dlqueue.Queue(self.path).list(), [])

    def test_waiting_jobs_can_be_moved_and_removed_but_a_running_one_cannot_be_removed(self):
        a, b, c = (self.q.add(job(n)) for n in ("a.iso", "b.iso", "c.iso"))
        self.q.move(c["qid"], -1)
        self.assertEqual(self.names(), ["a.iso", "c.iso", "b.iso"])
        self.q.move(c["qid"], -5)                               # past the top stays at the top
        self.assertEqual(self.names(), ["c.iso", "a.iso", "b.iso"])
        self.q.remove(a["qid"])
        self.assertEqual(self.names(), ["c.iso", "b.iso"])
        run = self.q.next()
        with self.assertRaisesRegex(ValueError, "Stop it first"):
            self.q.remove(run["qid"])

    def test_a_stopped_or_failed_job_can_be_tried_again(self):
        j = self.q.add(job("a.iso"))
        self.q.next()
        self.q.finish(j["qid"], "stopped", "Stopped")
        self.q.retry(j["qid"])
        self.assertEqual(self.q.next()["qid"], j["qid"])

    def test_clear_finished_keeps_waiting_and_running_jobs(self):
        a, b, c = (self.q.add(job(n)) for n in ("a.iso", "b.iso", "c.iso"))
        self.q.next()
        self.q.finish(a["qid"], "done", "ok")
        self.q.next()
        self.q.clear_finished()
        self.assertEqual([(j["name"], j["state"]) for j in self.q.list()], [("b.iso", "running"), ("c.iso", "waiting")])

    def test_only_the_newest_finished_jobs_are_kept(self):
        for i in range(dlqueue.KEEP_FINISHED + 5):
            j = self.q.add(job(f"{i}.iso"))
            self.q.next()
            self.q.finish(j["qid"], "done", "ok")
        names = self.names("done")
        self.assertEqual(len(names), dlqueue.KEEP_FINISHED)
        self.assertEqual(names[-1], f"{dlqueue.KEEP_FINISHED + 4}.iso")

    def test_queued_lists_the_files_waiting_or_running(self):
        a = self.q.add(job("a.iso"))
        self.q.add(job("b.iso"))
        self.q.next()
        self.assertEqual(self.q.queued(), {("Some_Item", "disc", "a.iso"): "running", ("Some_Item", "disc", "b.iso"): "waiting"})
        self.q.finish(a["qid"], "done", "ok")
        self.assertNotIn(("Some_Item", "disc", "a.iso"), self.q.queued())

    def test_the_file_is_written_whole(self):
        self.q.add(job("a.iso"))
        with open(self.path) as f:
            saved = json.load(f)
        self.assertEqual(saved["jobs"][0]["name"], "a.iso")
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_bad_fields_are_refused(self):
        with self.assertRaises(ValueError):
            self.q.add({"item": "x", "kind": "warez", "name": "a.iso"})
        with self.assertRaises(ValueError):
            self.q.add({"item": "x", "kind": "disc", "name": ""})


if __name__ == "__main__":
    unittest.main()
