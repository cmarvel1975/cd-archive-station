"""Station to station: add a friend by link + code, search their library, queue a disc, download it in
segments (pause / start / stop / restart), and file it in your own library. The friend's side keeps a few
upload slots and a first-come queue, and can mark a friend as trusted (approved at once)."""
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import network  # noqa: E402
import share  # noqa: E402
from fakeimages import FakeDisc  # noqa: E402


def wait(cond, secs=20):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond():
            return True
        time.sleep(0.05)
    return False


class _Friend:
    """A friend's station: their library with one verified disc, sharing on 127.0.0.1."""

    def __init__(self, root):
        self.disc = FakeDisc()
        d = os.path.join(root, "friend", "original", "Mafia", "Disc_01")
        os.makedirs(d)
        self.disc.write_cue_split(d, "Mafia_Disc_01")
        cat = lambda: [{"package": "Mafia", "title": "Mafia", "discs": [
            {"disc": 1, "status": "VERIFIED", "redump": "Mafia (USA) (Disc 1): 2/2 tracks",
             "copies": {"original": d}, "sizes": {"original": 1_000_000}}]}]
        self.S = share.Share(os.path.join(root, "friend_state.json"), cat, root, "")
        self.S.station = {"name": "Mike's station", "version": "0.8.0"}
        h = type("H", (share.GuestHandler,), {"S": self.S})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def approve_all(self):
        for r in self.S.state["requests"]:
            if r["status"] == "pending":
                self.S.decide(r["id"], True)


class NetworkBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.f = _Friend(root)
        self.code = self.f.S.create_invite("Chris", 7, "all")["code"]
        self.lib = os.path.join(root, "mine")
        os.makedirs(self.lib)
        self.secrets = {}
        self.filed = []

        def file_download(t, folder):
            self.filed.append((t["title"], sorted(os.listdir(folder))))
            dest = os.path.join(self.lib, "original", t["package"], f"Disc_{t['disc']:02d}")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(folder, dest)
            return {"status": "VERIFIED", "dest": dest, "message": "added"}
        self.N = network.Network(os.path.join(root, "network.json"), lambda: self.lib, file_download,
                                 lambda k: self.secrets.get(k, ""), self._set_secret, segment=64 * 1024)

    def _set_secret(self, k, v):
        if v:
            self.secrets[k] = v
        else:
            self.secrets.pop(k, None)

    def tearDown(self):
        self.N.stop_all()
        self.f.srv.shutdown()
        time.sleep(0.2)
        self.tmp.cleanup()

    def add(self):
        return self.N.add_friend(self.f.url, self.code)

    def _download(self, approve=True):
        fr = self.add()
        t = self.N.add_download(fr["id"], "Mafia", 1, "original")
        self.N.start()
        if approve:
            self.assertTrue(wait(lambda: any(r["status"] == "pending" for r in self.f.S.state["requests"])))
            self.f.approve_all()
        return t


class NetworkTests(NetworkBase):
    def test_add_friend_keeps_the_code_out_of_the_friend_list(self):
        fr = self.add()
        self.assertEqual(fr["name"], "Mike's station")
        self.assertEqual(self.secrets["friend_" + fr["id"]].replace("-", ""), self.code.replace("-", ""))
        self.assertNotIn(self.code, open(os.path.join(self.tmp.name, "network.json")).read())
        v = self.N.view()["friends"][0]
        self.assertTrue(v["online"])
        self.assertEqual((v["games"], v["discs"]), (1, 1))

    def test_wrong_code_is_refused_and_nothing_saved(self):
        with self.assertRaisesRegex(network.FriendError, "code"):
            self.N.add_friend(self.f.url, "AAAA-BBBB-CCCC")
        self.assertEqual(self.N.state["friends"], [])

    def test_only_https_links_except_this_pc(self):
        with self.assertRaises(ValueError):
            network.clean_url("http://example.com")
        self.assertEqual(network.clean_url("https://a-b-c.trycloudflare.com/"), "https://a-b-c.trycloudflare.com")

    def test_search_across_friends(self):
        fr = self.add()
        hits = self.N.search("maf")
        self.assertEqual(len(hits), 1)
        self.assertEqual((hits[0]["friend"], hits[0]["disc"], hits[0]["copy"]), (fr["id"], 1, "original"))
        self.assertEqual(self.N.search("doom"), [])


    def test_download_waits_for_approval_then_files_it(self):
        t = self._download(approve=False)
        self.assertTrue(wait(lambda: t["state"] == "waiting"))
        self.f.approve_all()
        self.assertTrue(wait(lambda: t["state"] == "done", 30), (t["state"], t["message"]))
        dest = os.path.join(self.lib, "original", "Mafia", "Disc_01")
        self.assertEqual(open(os.path.join(dest, "Mafia_Disc_01 (Track 2).bin"), "rb").read(), self.f.disc.t2)
        self.assertFalse(os.path.exists(self.N.part_path(t)))
        self.assertEqual(self.N.view()["transfers"][0]["got"], t["total"])

    def test_trusted_friend_needs_no_approval(self):
        inv = self.f.S.state["invites"][0]
        self.assertTrue(self.f.S.set_auto(inv["id"], True))
        t = self._download(approve=False)
        self.assertTrue(wait(lambda: t["state"] == "done", 30), (t["state"], t["message"]))

    def test_denied(self):
        t = self._download(approve=False)
        self.assertTrue(wait(lambda: any(r["status"] == "pending" for r in self.f.S.state["requests"])))
        self.f.S.decide(self.f.S.state["requests"][0]["id"], False)
        self.assertTrue(wait(lambda: t["state"] == "denied"))

    def test_pause_keeps_pieces_and_start_goes_on(self):
        slow = share.iter_range

        def drip(parts, a, b, chunk=1 << 20):
            for c in slow(parts, a, b, chunk=16 * 1024):
                time.sleep(0.01)
                yield c
        with mock.patch.object(share, "iter_range", drip):
            t = self._download()
            self.assertTrue(wait(lambda: network.have(t["done"]) > 0))
            self.N.action(t["id"], "pause")
            self.assertTrue(wait(lambda: t["state"] == "paused"))
        got = network.have(t["done"])
        self.assertGreater(got, 0)
        self.assertLess(got, t["total"])
        self.assertTrue(os.path.exists(self.N.part_path(t)))
        # the app restarts: the queue comes back from network.json
        self.N.stop_all()
        n2 = network.Network(self.N.state_path, lambda: self.lib, self.N.file_download, lambda k: self.secrets.get(k, ""),
                             self._set_secret, segment=64 * 1024)
        t2 = n2.transfer(t["id"])
        self.assertEqual(t2["state"], "paused")
        self.assertEqual(network.have(t2["done"]), got)
        self.N = n2
        n2.action(t2["id"], "start")
        n2.refresh()
        n2.start()
        self.assertTrue(wait(lambda: t2["state"] == "done", 30), (t2["state"], t2["message"]))
        dest = os.path.join(self.lib, "original", "Mafia", "Disc_01")
        self.assertEqual(open(os.path.join(dest, "Mafia_Disc_01 (Track 1).bin"), "rb").read(), self.f.disc.t1)

    def test_closing_right_after_pause_keeps_it_paused(self):
        """CI on main 2026-12-21: the app closed while the paused download was still saving, so it came back
        queued. stop_all now waits for the save."""
        real = network.Network.save

        def slow_save(n):
            time.sleep(0.4)
            real(n)
        with mock.patch.object(network.Network, "save", slow_save):
            self.test_pause_keeps_pieces_and_start_goes_on()

    def test_stop_throws_the_partial_file_away(self):
        slow = share.iter_range

        def drip(parts, a, b, chunk=1 << 20):
            for c in slow(parts, a, b, chunk=16 * 1024):
                time.sleep(0.02)
                yield c
        with mock.patch.object(share, "iter_range", drip):
            t = self._download()
            self.assertTrue(wait(lambda: network.have(t["done"]) > 0))
            self.N.action(t["id"], "stop")
            self.assertTrue(wait(lambda: t["state"] == "stopped"))
        self.assertFalse(os.path.exists(self.N.part_path(t)))
        self.assertEqual(t["done"], [])

    def test_damaged_download_is_not_filed(self):
        t = self._download()
        real = network.Network._fetch

        def corrupt(self_, c, t_, fo, a, b, rate):
            real(self_, c, t_, fo, a, b, rate)
            if a == 0:
                fo.seek(200)
                fo.write(b"XXXX")
        with mock.patch.object(network.Network, "_fetch", corrupt):
            self.assertTrue(wait(lambda: t["state"] in ("error", "done"), 30))
        self.assertEqual(t["state"], "error")
        self.assertEqual(self.filed, [])

    def test_queue_order_and_priority(self):
        fr = self.add()
        a = self.N.add_download(fr["id"], "Mafia", 1, "original")
        self.assertIs(self.N.add_download(fr["id"], "Mafia", 1, "original"), a)       # no duplicates
        self.N.state["transfers"].append(dict(a, id="b2", order=a["order"] + 1, package="Other"))
        self.N.action("b2", "up")
        self.assertEqual([t["id"] for t in sorted(self.N.state["transfers"], key=lambda x: x["order"])], ["b2", a["id"]])

    def test_already_in_my_library_is_refused_up_front(self):
        fr = self.add()
        self.N.have_local = lambda p, d, c: (p, d, c) == ("Mafia", 1, "original")
        with self.assertRaisesRegex(ValueError, "already in your library"):
            self.N.add_download(fr["id"], "Mafia", 1, "original")

    def test_remove_friend_forgets_the_code(self):
        fr = self.add()
        self.N.remove_friend(fr["id"])
        self.assertEqual(self.secrets, {})
        self.assertEqual(self.N.search(""), [])


class UploadSlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = share.Share(os.path.join(self.tmp.name, "s.json"), lambda: [], self.tmp.name, "")
        self.S.slots = 2

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_come_first_served(self):
        self.assertEqual(self.S.take_slot("a"), 0)
        self.assertEqual(self.S.take_slot("b"), 0)
        self.assertEqual(self.S.take_slot("c"), 1)
        self.assertEqual(self.S.take_slot("d"), 2)
        self.assertEqual(self.S.take_slot("a"), 0)             # a download that has a slot keeps it
        self.assertEqual(self.S.queue_place("d"), 2)

    def test_idle_download_gives_its_slot_to_the_next_in_line(self):
        self.S.take_slot("a")
        self.S.take_slot("b")
        self.assertEqual(self.S.take_slot("c"), 1)
        self.assertEqual(self.S.take_slot("d"), 2)
        self.S.serving["a"] -= share.SLOT_IDLE_S + 1
        self.assertEqual(self.S.take_slot("d"), 2)             # not d's turn: c is first
        self.assertEqual(self.S.take_slot("c"), 0)
        self.assertEqual(self.S.take_slot("d"), 1)

    def test_queued_download_that_stops_asking_leaves_the_queue(self):
        self.S.take_slot("a")
        self.S.take_slot("b")
        self.S.take_slot("c")
        self.S.take_slot("d")
        self.S.queue["c"][1] -= share.QUEUE_IDLE_S + 1
        self.assertEqual(self.S.take_slot("d"), 1)

    def test_trusted_invite_approves_at_once(self):
        d = os.path.join(self.tmp.name, "disc")
        os.makedirs(d)
        open(os.path.join(d, "g.iso"), "wb").write(b"x" * 4096)
        cat = [{"package": "G", "title": "G", "discs": [{"disc": 1, "status": "VERIFIED", "copies": {"original": d}}]}]
        self.S.catalogue = lambda: cat
        inv = self.S.invite(self.S.create_invite("Pal", 7, "all", auto=True)["id"])
        r, err = self.S.add_request(inv, "G", "1", "original", "")
        self.assertEqual(r["status"], "approved")
        self.assertTrue(wait(lambda: r["id"] in self.S.layouts))        # and the download is prepared right away


if __name__ == "__main__":
    unittest.main()
