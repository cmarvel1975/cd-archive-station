"""Owner, 12-25: "codes that don't expire, a way to edit a user's code or access after it's created, and the
ability to revoke access". Invites can now be made with no end date, changed later (name, what they can see,
how long, trusted) and given a new code; revoke still signs the friend out at once."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import share  # noqa: E402


class InviteEdit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.S = share.Share(str(Path(self.tmp) / "share.json"), lambda: [], self.tmp, None)

    def login(self, code):
        return self.S.login(code, "10.0.0.9")

    def test_a_code_with_no_end_date_never_expires(self):
        inv = self.S.create_invite("2Pac", 0, "all")
        self.assertIsNone(inv["expires"])
        i = self.S.invite(inv["id"])
        i["created"] -= 10 * 365 * 86400                      # ten years on, it still works
        self.assertIsNotNone(self.S.live_invite(inv["id"]))
        sid, err = self.login(inv["code"])
        self.assertIsNone(err)
        self.assertTrue(sid)
        self.assertIn(inv["id"], [x["id"] for x in self.S.owner_view()["invites"]])
        self.assertEqual(self.S.clear("invites"), 0)            # tidy-up leaves it alone

    def test_edit_changes_name_access_expiry_and_trust(self):
        inv = self.S.create_invite("Mike", 7, "all")
        ok, msg = self.S.edit_invite(inv["id"], name="Mike T", scope=["Quake"], days=0, auto=True)
        self.assertTrue(ok, msg)
        i = self.S.invite(inv["id"])
        self.assertEqual((i["name"], i["scope"], i["expires"], i["auto"]), ("Mike T", ["Quake"], None, True))
        ok, _ = self.S.edit_invite(inv["id"], days=3)
        self.assertAlmostEqual(self.S.invite(inv["id"])["expires"], time.time() + 3 * 86400, delta=5)
        self.assertEqual(self.S.invite(inv["id"])["scope"], ["Quake"])      # what isn't given stays

    def test_an_expired_invite_can_be_brought_back_by_editing(self):
        inv = self.S.create_invite("Old", 1, "all")
        self.S.invite(inv["id"])["expires"] = time.time() - 60
        self.assertIsNone(self.S.live_invite(inv["id"]))
        self.assertTrue(self.S.edit_invite(inv["id"], days=0)[0])
        self.assertIsNotNone(self.S.live_invite(inv["id"]))

    def test_a_revoked_invite_cannot_be_edited_back_to_life(self):
        inv = self.S.create_invite("Gone", 7, "all")
        self.S.revoke(inv["id"])
        self.assertFalse(self.S.edit_invite(inv["id"], days=0)[0])
        self.assertIsNone(self.S.live_invite(inv["id"]))

    def test_new_code_stops_the_old_one_and_signs_them_out(self):
        inv = self.S.create_invite("Mike", 0, "all")
        sid, _ = self.login(inv["code"])
        new = self.S.new_code(inv["id"])
        self.assertTrue(new and new["code"] != inv["code"])
        self.assertIsNone(self.S.session(sid))
        self.assertIsNotNone(self.login(inv["code"])[1])        # old code refused
        self.assertIsNone(self.login(new["code"])[1])           # new one works
        self.assertEqual(self.S.invite(inv["id"])["name"], "Mike")

    def test_bad_edits_are_refused(self):
        inv = self.S.create_invite("Mike", 7, "all")
        self.assertFalse(self.S.edit_invite("nope", name="x")[0])
        self.assertFalse(self.S.edit_invite(inv["id"], scope=[])[0])
        self.assertFalse(self.S.edit_invite(inv["id"], days=-4)[0])

    def test_create_still_caps_days_and_accepts_never(self):
        self.assertIsNone(self.S.create_invite("A", "never", "all")["expires"])
        e = self.S.create_invite("B", 400, "all")["expires"]
        self.assertAlmostEqual(e, time.time() + 365 * 86400, delta=5)


if __name__ == "__main__":
    unittest.main()
