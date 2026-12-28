"""Owner, 12-25: "we want the logs coming to the portal for AI to pick up and diagnose issues, use the same
api key to upload those reports so they are not public and we can get rid of the GitHub integration".
Problem reports go to the staff portal with the PC's activation token; only admins read them, on the
Admin › Problem reports page or with `server.py reports` on the server."""
import io
import json
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_staff_portal as base  # noqa: E402
portal = base.portal

REP = {"title": "[auto] repair: PermissionError: [Errno 13]", "fingerprint": "abc123def456", "action": "repair",
       "kind": "crash", "version": "0.26.1", "body": "Traceback (most recent call last):\n  File repair.py\nPermissionError"}


class Reports(base.PortalTests):
    def pc(self):
        sid, csrf = self.account()
        k = self.key_for(sid, csrf)
        st, a = self.api("/api/v1/activate", {"key": k, "machine": "m1", "machine_name": "DIGIDESKTOP"})
        return sid, csrf, a["token"]

    def test_only_an_activated_pc_can_send_a_report(self):
        self.assertEqual(self.api("/api/v1/report", REP)[0], 401)
        self.assertEqual(self.api("/api/v1/report", REP, "not-a-token")[0], 401)
        sid, csrf, tok = self.pc()
        st, out = self.api("/api/v1/report", REP, tok)
        self.assertEqual((st, out["ok"], out["new"]), (200, True, True))
        row = self.S.one("select * from reports")
        self.assertEqual((row["machine_name"], row["kind"], row["version"]), ("DIGIDESKTOP", "crash", "0.26.1"))
        self.assertIn("PermissionError", row["body"])

    def test_the_same_problem_again_counts_up_instead_of_a_new_report(self):
        sid, csrf, tok = self.pc()
        self.api("/api/v1/report", REP, tok)
        st, out = self.api("/api/v1/report", {**REP, "body": "second time"}, tok)
        self.assertFalse(out["new"])
        rows = self.S.q("select * from reports")
        self.assertEqual((len(rows), rows[0]["count"], rows[0]["body"]), (1, 2, "second time"))
        self.api("/api/v1/report", {**REP, "fingerprint": "ffff00001111"}, tok)
        self.assertEqual(len(self.S.q("select * from reports")), 2)

    def test_bad_reports_are_refused(self):
        sid, csrf, tok = self.pc()
        self.assertEqual(self.api("/api/v1/report", {**REP, "title": ""}, tok)[0], 400)
        self.assertEqual(self.api("/api/v1/report", {**REP, "kind": "<script>"}, tok)[1]["ok"], True)   # kind cleaned
        self.assertEqual(self.S.one("select kind from reports order by id desc")["kind"], "task")
        big = {**REP, "fingerprint": "b" * 12, "body": "x" * (600 * 1024)}
        self.assertEqual(self.api("/api/v1/report", big, tok)[0], 400)                # over the size limit

    def test_a_slightly_too_big_report_gets_an_answer_not_a_broken_upload(self):
        """Release run 51700327539 (runner, Python 3.14): the portal answered 400 before reading the body and
        closed, so the PC's upload broke with BrokenPipeError instead of reading "over 512 KB"."""
        import socket
        import time
        sid, csrf, tok = self.pc()
        body = json.dumps({**REP, "body": "x" * (600 * 1024)}).encode()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(f"POST /api/v1/report HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {tok}\r\n"
                  f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode())
        time.sleep(0.5)                                        # the server has seen the length by now
        s.sendall(body)                                        # must not break: the server reads it away
        reply = b""
        while b"\r\n\r\n" not in reply:
            got = s.recv(4096)
            if not got:
                break
            reply += got
        s.close()
        self.assertTrue(reply.startswith(b"HTTP/1.0 400") or reply.startswith(b"HTTP/1.1 400"), reply[:80])

    def test_only_admins_read_them_and_text_is_escaped(self):
        sid, csrf, tok = self.pc()
        self.api("/api/v1/report", {**REP, "body": "<script>alert(1)</script>"}, tok)
        rid = self.S.one("select id from reports")["id"]
        r, d = self.req("GET", "/admin/reports", cookie=sid)
        self.assertEqual(r.status, 200)
        self.assertIn(b"PermissionError", d)
        r, d = self.req("GET", f"/admin/reports/{rid}", cookie=sid)
        self.assertEqual(r.status, 200)
        self.assertIn(b"&lt;script&gt;", d)
        self.assertNotIn(b"<script>", d)
        self.assertEqual(self.req("GET", "/admin/reports")[0].status, 303)            # not signed in
        code = self.S.invite("staff@example.com", False)
        self.req("POST", f"/invite/{code}", {"name": "Cy", "password": "staff password 1", "password2": "staff password 1"})
        r, _ = self.req("POST", "/login", {"email": "staff@example.com", "password": "staff password 1"})
        sid2 = re.search(r"gs_s=([^;]+)", r.getheader("Set-Cookie")).group(1)
        self.assertEqual(self.req("GET", "/admin/reports", cookie=sid2)[0].status, 403)
        self.assertEqual(self.req("GET", f"/admin/reports/{rid}", cookie=sid2)[0].status, 403)

    def test_admin_can_mark_one_fixed_and_it_opens_again_if_it_comes_back(self):
        sid, csrf, tok = self.pc()
        self.api("/api/v1/report", REP, tok)
        rid = self.S.one("select id from reports")["id"]
        r, _ = self.req("POST", f"/admin/reports/{rid}/fixed", {"csrf": csrf}, cookie=sid)
        self.assertEqual(r.status, 303)
        self.assertIsNotNone(self.S.one("select resolved from reports")["resolved"])
        self.api("/api/v1/report", REP, tok)
        self.assertEqual(len(self.S.q("select * from reports")), 2)                  # came back: a new open report

    def test_reports_command_prints_json_for_the_ai(self):
        sid, csrf, tok = self.pc()
        self.api("/api/v1/report", REP, tok)
        buf = io.StringIO()
        with redirect_stdout(buf):
            portal.main(["reports", "--data", self.tmp.name])
        out = json.loads(buf.getvalue())
        self.assertEqual(out[0]["title"], REP["title"])
        self.assertIn("body", out[0])
        self.assertEqual(out[0]["pc"], "DIGIDESKTOP")
        # Close the fixture's independent connection to prove main() released its own.
        self.S.close()
        (Path(self.tmp.name) / "portal.db").unlink()

    def test_reports_command_closes_store_when_report_query_raises(self):
        self.S.close()
        with patch.object(portal.Store, "reports", side_effect=RuntimeError("query failed")):
            with self.assertRaisesRegex(RuntimeError, "query failed"):
                portal.main(["reports", "--data", self.tmp.name])
        # On Windows this fails with a sharing violation if main() leaked its connection.
        (Path(self.tmp.name) / "portal.db").unlink()


for _n in [n for n in dir(base.PortalTests) if n.startswith("test_")]:
    setattr(Reports, _n, None)          # the staff portal's own tests run in their own file
