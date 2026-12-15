"""0.8.1 hardening, from an independent review of the 0.8.0 Network / sharing / import code. Each test is a
way a friend's station, a crafted image or two jobs at once could hurt the library, and must not."""
import csv
import http.client
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import imageconv  # noqa: E402
import importer  # noqa: E402
import network  # noqa: E402
import share  # noqa: E402
from fakeimages import FakeDisc  # noqa: E402
from test_network import NetworkBase, wait  # noqa: E402
from test_share_download import SegmentedBase  # noqa: E402


# ---------------------------------------------------------------- 1. names from a friend never become paths
class PackageNameTests(unittest.TestCase):
    def test_only_plain_package_names(self):
        for ok in ("Mafia", "Age_of_Empires_II", "movies/Alien_1979", "Veselaya_ferma_Drevnij_Rim"):
            self.assertTrue(network.valid_package(ok), ok)
        for bad in ("../../../ESCAPED", "/etc", "C:\\Windows", "a/b", "movies/../x", "", ".", "..", "x" * 200,
                    "Mafia\x00", "movies/"):
            self.assertFalse(network.valid_package(bad), bad)


class FriendLibraryTests(NetworkBase):
    def test_listing_with_a_path_for_a_name_is_ignored(self):
        fr = self.add()
        lib = self.N.cache[fr["id"]]["library"]
        lib.append({"package": "../../../ESCAPED", "title": "Evil", "discs": [
            {"disc": 1, "status": "VERIFIED", "copies": ["fixed"], "sizes": {"fixed": 10}}]})
        self.assertEqual([r["package"] for r in self.N.search("")], ["Mafia"])
        with self.assertRaises(ValueError):
            self.N.add_download(fr["id"], "../../../ESCAPED", 1, "fixed")

    def test_unknown_copy_is_refused_when_queued(self):
        fr = self.add()
        self.N.cache[fr["id"]]["library"][0]["discs"][0]["copies"].append("../x")
        with self.assertRaises(ValueError):
            self.N.add_download(fr["id"], "Mafia", 1, "../x")

    def test_huge_size_from_a_friend_is_refused_before_any_disk_is_used(self):
        real = self.f.S.guest_requests

        def inflated(inv):
            out = real(inv)
            for e in out:
                if e.get("ready"):
                    e["download_size"] = 1 << 40
            return out
        self.f.S.guest_requests = inflated
        t = self._download()
        self.assertTrue(wait(lambda: t["state"] == "error", 30), (t["state"], t["message"]))
        self.assertIn("size", t["message"])
        p = self.N.part_path(t)
        self.assertFalse(os.path.exists(p) and os.path.getsize(p) > 10 << 20)

    def test_the_download_binds_to_its_own_request(self):
        fr = self.add()
        c = self.N.client(fr["id"])
        js = c.ask("Mafia", 1, "original")
        self.assertTrue(js.get("id"))
        self.assertEqual(c.requests()[0]["package"], "Mafia")

    def test_station_name_is_cleaned(self):
        self.f.S.station = {"name": "Evil\nline<script>" + "x" * 300, "version": "0.8.0"}
        fr = self.add()
        self.assertNotIn("\n", fr["name"])
        self.assertNotIn("<", fr["name"])
        self.assertLessEqual(len(fr["name"]), 60)

    def test_a_damaged_zip_is_thrown_away_so_start_downloads_it_again(self):
        fr = self.add()
        t = self.N.add_download(fr["id"], "Mafia", 1, "original")
        part = self.N.part_path(t)
        os.makedirs(os.path.dirname(part), exist_ok=True)
        open(part, "wb").write(os.urandom(5000))
        t.update(total=5000, done=[[0, 4999]])
        with self.assertRaises(ValueError):
            self.N._unpack(t, part)
        self.assertFalse(os.path.exists(part))
        self.assertEqual(t["done"], [])


class ZipCheckTests(unittest.TestCase):
    def test_only_stored_zips_no_bigger_than_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.zip")
            with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("big.bin", bytes(5 << 20))           # 5 MB of zeros packs to a few KB: a bomb in miniature
            with zipfile.ZipFile(p) as z, self.assertRaises(ValueError):
                network.check_zip(z, os.path.getsize(p))
            with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
                z.writestr("x.bin", b"abc")
            with zipfile.ZipFile(p) as z:
                network.check_zip(z, os.path.getsize(p))


class UrlTests(unittest.TestCase):
    def test_share_links_are_cloudflare_links(self):
        self.assertEqual(network.clean_url("https://a-b-c.trycloudflare.com"), "https://a-b-c.trycloudflare.com")
        self.assertEqual(network.clean_url("http://127.0.0.1:8123"), "http://127.0.0.1:8123")
        for bad in ("https://192.168.1.5", "https://intranet", "https://10.0.0.1:8080", "https://evil.example.com",
                    "https://trycloudflare.com.evil.net"):
            with self.assertRaises(ValueError, msg=bad):
                network.clean_url(bad)


# ---------------------------------------------------------------- 2. crafted image files stay inside their folder
class ImageContainmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.d = os.path.join(self.root, "img")
        os.makedirs(self.d)
        self.secret = os.path.join(self.root, "SECRET.dat")
        open(self.secret, "wb").write(os.urandom(2352 * 300))

    def tearDown(self):
        self.tmp.cleanup()

    def test_mds_naming_a_file_outside_its_folder_is_refused(self):
        disc = FakeDisc(with_audio=False)
        for name in (self.secret, "*/../../SECRET.dat", "../SECRET.dat"):
            p = disc.write_mds(self.d, "g", mdf_name=name)
            with self.assertRaises(ValueError, msg=name):
                imageconv.open_image(p)

    def test_hash_list_naming_files_outside_is_ignored(self):
        open(os.path.join(self.d, "game.bin"), "wb").write(b"x")
        open(os.path.join(self.d, "game.sfv"), "w").write(f"../SECRET.dat 00000000\n{self.secret} 00000000\n")
        opened = []
        real_open = open

        def spy(p, *a, **k):
            opened.append(os.path.realpath(p) if isinstance(p, str) else p)
            return real_open(p, *a, **k)
        import builtins
        old = builtins.open
        builtins.open = spy
        try:
            importer._check_download(self.d, "game", ["game.bin"], lambda m: None)
        finally:
            builtins.open = old
        self.assertNotIn(os.path.realpath(self.secret), opened)


# ---------------------------------------------------------------- 7. header fields are checked
class ImageFieldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_mds_sector_size_zero(self):
        p = FakeDisc(with_audio=False).write_mds(self.d, "g")
        b = bytearray(open(p, "rb").read())
        o = 88 + 24 + 3 * 80                                  # first track block
        struct.pack_into("<H", b, o + 0x10, 0)
        open(p, "wb").write(b)
        with self.assertRaises(ValueError):
            imageconv.open_image(p)

    def test_nrg_sector_size_zero(self):
        p = FakeDisc(with_audio=False).write_nrg(self.d, "g")
        b = bytearray(open(p, "rb").read())
        o = b.rindex(b"DAOX") + 8 + 22
        struct.pack_into(">H", b, o + 12, 0)
        open(p, "wb").write(b)
        with self.assertRaises(ValueError):
            imageconv.open_image(p)

    def test_nrg_metadata_offset_zero(self):
        p = FakeDisc(with_audio=False).write_nrg(self.d, "g")
        b = bytearray(open(p, "rb").read())
        struct.pack_into(">Q", b, len(b) - 8, 0)
        open(p, "wb").write(b)
        with self.assertRaises(ValueError):
            imageconv.open_image(p)

    def test_cue_with_indexes_going_backwards(self):
        disc = FakeDisc()
        p = disc.write_cue_single(self.d, "g")
        txt = open(p).read().replace("INDEX 01 00:00:00", "INDEX 01 00:30:00", 1)
        open(p, "w").write(txt)
        with self.assertRaises(ValueError):
            imageconv.open_image(p)


# ---------------------------------------------------------------- 3. two writers never lose INVENTORY rows
class InventoryLockTests(unittest.TestCase):
    def test_parallel_rows_all_survive(self):
        import cdarchive
        with tempfile.TemporaryDirectory() as d:
            inv = os.path.join(d, "INVENTORY.csv")
            errors = []

            def writer(k):
                for i in range(15):
                    dest = os.path.join(d, f"p{k}_{i}")
                    os.makedirs(dest)
                    r = {"package": f"P{k}", "disc": i + 1, "title": f"Game {k}", "dest": dest, "files": [],
                         "image": "", "status": "IMPORTED", "notes": "x", "source": "t"}
                    try:
                        importer.add_inventory_row(inv, cdarchive.FIELDS, r)
                    except Exception as e:  # noqa: BLE001
                        errors.append(e)
            ts = [threading.Thread(target=writer, args=(k,)) for k in range(8)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            self.assertEqual(errors, [])
            with open(inv, encoding="utf-8-sig", newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 8 * 15)

    def test_titles_cannot_become_spreadsheet_formulas(self):
        import cdarchive
        with tempfile.TemporaryDirectory() as d:
            inv = os.path.join(d, "INVENTORY.csv")
            r = {"package": "P", "disc": 1, "title": "=HYPERLINK(\"http://x\")", "dest": d, "files": [], "image": "",
                 "status": "IMPORTED", "notes": "+cmd", "source": "t"}
            importer.add_inventory_row(inv, cdarchive.FIELDS, r)
            row = next(csv.DictReader(open(inv, encoding="utf-8-sig", newline="")))
            self.assertFalse(row["title"].startswith("="))
            self.assertFalse(row["notes"].startswith("+"))


# ---------------------------------------------------------------- 5, 9, 10. the sharing side
class ShareHardeningTests(SegmentedBase):
    def test_wrong_codes_from_many_places_do_not_lock_out_friends(self):
        code = self.S.create_invite("Friend", 7, "all")["code"]
        for i in range(40):
            self.S.login("ZZZZ-ZZZZ-ZZZZ", f"203.0.113.{i}")
        sid, err = self.S.login(code, "198.51.100.7")
        self.assertTrue(sid, err)

    def test_if_range_for_an_old_copy_gets_the_whole_new_zip(self):
        rid = self.approved()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", f"/dl/{rid}", headers={"Host": "127.0.0.1", "Cookie": self.cookie, "Range": "bytes=100-199",
                                                 "If-Range": '"0123456789abcdef01234567"'})
        r = c.getresponse()
        body = r.read()
        self.assertEqual(r.status, 200)
        self.assertGreater(len(body), 100)
        st, hdr, _ = self.get_range(rid, "bytes=100-199")
        c.request("GET", f"/dl/{rid}", headers={"Host": "127.0.0.1", "Cookie": self.cookie, "Range": "bytes=100-199",
                                                 "If-Range": hdr["ETag"]})
        r = c.getresponse()
        self.assertEqual((r.status, len(r.read())), (206, 100))

    def test_negative_content_length_is_refused(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest("POST", "/api/request", skip_host=True, skip_accept_encoding=True)
        c.putheader("Host", "127.0.0.1")
        c.putheader("Cookie", self.cookie)
        c.putheader("Content-Length", "-1")
        c.endheaders()
        c.send(b"{}")
        r = c.getresponse()
        self.assertEqual(r.status, 400)

    def test_requests_name_their_package(self):
        st, _, b = self.req("POST", "/api/request", {"package": "Game", "disc": "1", "copy": "original"})
        self.assertTrue(json.loads(b).get("id"))
        st, _, b = self.req("GET", "/api/requests")
        self.assertEqual(json.loads(b)[0]["package"], "Game")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- per-piece checksums (research: eMule AICH / BitTorrent v2)
class PieceHashTests(NetworkBase):
    def test_owner_lists_a_sha256_per_piece_of_the_zip(self):
        import hashlib
        self.f.S.hash_seg = 64 * 1024
        fr = self.add()
        c = self.N.client(fr["id"])
        rid = c.ask("Mafia", 1, "original")["id"]
        self.f.approve_all()
        self.assertTrue(wait(lambda: any(r.get("ready") for r in c.requests()), 20))
        js = c.get(f"/api/hashes/{rid}")
        lay = self.f.S.layouts[rid]
        whole = b"".join(share.iter_range(lay["parts"], 0, lay["size"] - 1))
        seg = js["seg"]
        self.assertEqual(seg, 64 * 1024)
        self.assertEqual(js["sha256"], [hashlib.sha256(whole[i:i + seg]).hexdigest() for i in range(0, len(whole), seg)])

    def test_a_piece_that_arrives_damaged_is_fetched_again_on_its_own(self):
        from unittest import mock
        self.f.S.hash_seg = 64 * 1024
        logs = []
        self.N.log = logs.append
        real = network.Network._fetch
        hits = {"n": 0}

        def corrupt_once(self_, c, t_, fo, a, b, rate):
            real(self_, c, t_, fo, a, b, rate)
            if a == 65536 and hits["n"] == 0:
                hits["n"] += 1
                fo.seek(a + 10)
                fo.write(b"XXXX")
                fo.flush()
        with mock.patch.object(network.Network, "_fetch", corrupt_once):
            t = self._download()
            self.assertTrue(wait(lambda: t["state"] in ("done", "error"), 30), t["state"])
        self.assertEqual(t["state"], "done", t["message"])
        self.assertTrue(any("damaged" in m and "again" in m for m in logs), logs)
        dest = os.path.join(self.lib, "original", "Mafia", "Disc_01")
        self.assertEqual(open(os.path.join(dest, "Mafia_Disc_01 (Track 1).bin"), "rb").read(), self.f.disc.t1)

    def test_cut_ranges(self):
        self.assertEqual(network.cut([[0, 99]], 10, 19), [[0, 9], [20, 99]])
        self.assertEqual(network.cut([[0, 9], [20, 29]], 0, 25), [[26, 29]])


# ---------------------------------------------------------------- direct station-to-station transfers
class CertificateTests(unittest.TestCase):
    def test_self_made_certificate_works_with_python_tls(self):
        import socket
        import ssl
        import direct
        cert, key = direct.make_certificate()
        with tempfile.TemporaryDirectory() as d:
            cp, kp = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
            open(cp, "w").write(cert)
            open(kp, "w").write(key)
            sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sctx.load_cert_chain(cp, kp)
            ls = socket.socket()
            ls.bind(("127.0.0.1", 0))
            ls.listen(1)

            def serve():
                c, _ = ls.accept()
                with sctx.wrap_socket(c, server_side=True) as s:
                    s.sendall(b"hi")
            threading.Thread(target=serve, daemon=True).start()
            fp = direct.fingerprint(cert)
            conn = direct.Pinned("127.0.0.1", ls.getsockname()[1], fp)
            conn.connect()
            self.assertEqual(conn.sock.recv(2), b"hi")
            conn.close()
            ls.close()

    def test_wrong_fingerprint_is_refused(self):
        import socket
        import ssl
        import direct
        cert, key = direct.make_certificate()
        with tempfile.TemporaryDirectory() as d:
            cp, kp = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
            open(cp, "w").write(cert)
            open(kp, "w").write(key)
            sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sctx.load_cert_chain(cp, kp)
            ls = socket.socket()
            ls.bind(("127.0.0.1", 0))
            ls.listen(1)

            def serve():
                c, _ = ls.accept()
                try:
                    with sctx.wrap_socket(c, server_side=True) as s:
                        s.recv(1)
                except OSError:
                    pass
            threading.Thread(target=serve, daemon=True).start()
            conn = direct.Pinned("127.0.0.1", ls.getsockname()[1], "0" * 64)
            with self.assertRaises(ssl.SSLError):
                conn.connect()
            ls.close()


class DirectTransferTests(NetworkBase):
    def setUp(self):
        import direct
        super().setUp()
        direct.ALLOW_LOOPBACK = True
        self.addCleanup(setattr, direct, "ALLOW_LOOPBACK", False)
        self.D = direct.DirectServer(self.f.S, self.tmp.name, port=0, port_mapping=False).start()
        self.f.S.direct = self.D
        self.D.port = self.D.srv.server_address[1]
        self.D.candidates = lambda: [{"addr": "127.0.0.1", "kind": "lan"}]
        self.addCleanup(self.D.stop)

    def test_disc_comes_straight_from_the_friends_pc(self):
        served = []
        real = share.GuestHandler._download

        def spy(h, inv, rid, how="link"):
            served.append(how)
            return real(h, inv, rid, how)
        from unittest import mock
        with mock.patch.object(share.GuestHandler, "_download", spy):
            t = self._download()
            self.assertTrue(wait(lambda: t["state"] in ("done", "error"), 30), t["state"])
        self.assertEqual(t["state"], "done", t["message"])
        self.assertIn("direct", served)
        self.assertEqual(set(served) - {"direct"}, set(), served)
        dest = os.path.join(self.lib, "original", "Mafia", "Disc_01")
        self.assertEqual(open(os.path.join(dest, "Mafia_Disc_01 (Track 1).bin"), "rb").read(), self.f.disc.t1)

    def test_direct_server_needs_the_requests_token(self):
        import direct
        t = self._download()
        self.assertTrue(wait(lambda: t["state"] in ("done", "error"), 30))
        rid = self.f.S.state["requests"][0]["id"]
        rt = {"addr": "127.0.0.1", "port": self.D.port, "fp": self.D.fp, "token": "wrong", "kind": "lan"}
        r, c = direct.open_range(rt, rid, 0, 9)
        self.assertEqual(r.status, 403)
        c.close()

    def test_falls_back_to_the_link_when_no_direct_path_answers(self):
        self.D.candidates = lambda: [{"addr": "127.0.0.1", "kind": "lan", "port": 1}]
        t = self._download()
        self.assertTrue(wait(lambda: t["state"] in ("done", "error"), 40), t["state"])
        self.assertEqual(t["state"], "done", t["message"])


class DirectStartTests(unittest.TestCase):
    """Starting sharing must answer at once: the certificate and the router port are done in the background."""

    def test_start_returns_at_once_and_a_stopped_share_drops_the_server(self):
        import threading
        import time as _t
        import direct
        import station_ui
        gate, made = threading.Event(), []

        class SlowServer:
            def __init__(self, *a, **k):
                self.port, self.stopped = 47631, False

            def start(self):
                gate.wait(5)
                made.append(self)
                return self

            def stop(self):
                self.stopped = True

        class FakeShare:
            direct, status = None, "on"
            active = property(lambda s: s.status in ("starting", "on"))

            def log(self, *a):
                pass
        old_srv, old_cfg = direct.DirectServer, station_ui.cfg
        direct.DirectServer, station_ui.cfg = SlowServer, lambda: {}
        try:
            S = FakeShare()
            t0 = _t.time()
            station_ui._direct_start(S)
            self.assertLess(_t.time() - t0, 0.5)
            S.status = "off"                       # the owner pressed Stop while it was starting
            gate.set()
            for _ in range(50):
                if made and not S.direct_starting:
                    break
                _t.sleep(0.05)
            self.assertIsNone(S.direct)
            self.assertTrue(made[0].stopped)
        finally:
            direct.DirectServer, station_ui.cfg = old_srv, old_cfg
