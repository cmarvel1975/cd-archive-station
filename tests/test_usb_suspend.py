"""USB selective suspend lets Windows cut power to a USB port it thinks is idle. A slim USB disc drive (the station's
LG GT50N) then has to spin up again between commands, and long damaged-disc reads are where USB drives stop
answering. The drive report card says when it is on for a USB drive and offers one button to turn it off
(the current power plan, plugged in and on battery)."""
import os
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import drivecard  # noqa: E402
import hostos  # noqa: E402
import scsi  # noqa: E402

POWERCFG_ON = """Power Scheme GUID: 1ef0157d-40d0-4319-aef1-280d601aacea  (Ultimate Performance)
  Subgroup GUID: 2a737441-1930-4402-8d77-b2bebba308a3  (USB settings)
    Power Setting GUID: 48e6b7a6-50f5-4782-a5d4-53bb8f07e226  (USB selective suspend setting)
      Possible Setting Index: 000
      Possible Setting Friendly Name: Disabled
      Possible Setting Index: 001
      Possible Setting Friendly Name: Enabled
    Current AC Power Setting Index: 0x00000001
    Current DC Power Setting Index: 0x00000000
"""


class PowerPlanTests(unittest.TestCase):
    def test_reads_both_settings(self):
        self.assertEqual(hostos.parse_usb_suspend(POWERCFG_ON), {"ac": True, "dc": False})

    def test_unreadable_answer_is_unknown(self):
        self.assertIsNone(hostos.parse_usb_suspend("The power scheme, subgroup or setting specified does not exist."))

    def test_turning_it_off_sets_both_and_applies_the_plan(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        ok, msg = hostos.set_usb_suspend(False, run=run, windows=True)
        self.assertTrue(ok, msg)
        self.assertEqual([c[1] for c in calls], ["/setacvalueindex", "/setdcvalueindex", "/setactive"])
        self.assertEqual(calls[0][2:], ["SCHEME_CURRENT", hostos.USB_SUB, hostos.USB_SUSPEND, "0"])

    def test_a_refusal_is_reported(self):
        def run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "Access is denied.")
        ok, msg = hostos.set_usb_suspend(False, run=run, windows=True)
        self.assertFalse(ok)
        self.assertIn("Access is denied", msg)

    def test_not_on_linux(self):
        self.assertIsNone(hostos.usb_suspend(windows=False))
        self.assertFalse(hostos.set_usb_suspend(False, windows=False)[0])


class BusTypeTests(unittest.TestCase):
    def descriptor(self, bus):
        return struct.pack("<IIBBBBIIIII", 1, 40, 5, 0, 1, 0, 0, 0, 0, 0, bus) + bytes(8)

    def test_bus_from_storage_descriptor(self):
        self.assertEqual(scsi.bus_from_descriptor(self.descriptor(7)), "usb")
        self.assertEqual(scsi.bus_from_descriptor(self.descriptor(11)), "sata")
        self.assertEqual(scsi.bus_from_descriptor(self.descriptor(2)), "atapi")
        self.assertIsNone(scsi.bus_from_descriptor(b"\0" * 10))

    def test_linux_bus_from_sysfs_path(self):
        self.assertEqual(scsi.bus_from_sysfs("/sys/devices/pci0000:00/0000:00:14.0/usb2/2-1/2-1:1.0/host6/target6:0:0/6:0:0:0"), "usb")
        self.assertEqual(scsi.bus_from_sysfs("/sys/devices/pci0000:00/0000:00:17.0/ata3/host2/target2:0:0/2:0:0:0"), "sata")


class CardTests(unittest.TestCase):
    INQ = {"vendor": "HL-DT-ST", "product": "DVD+-RW GT50N", "firmware": "A101"}

    def lines(self, c):
        return [t for _, t in c["lines"]]

    def test_usb_drive_with_suspend_on_gets_a_warning_and_a_fix(self):
        c = drivecard.card(self.INQ, {}, bus="usb", usb_suspend={"ac": True, "dc": True})
        warn = [t for k, t in c["lines"] if k == "warn" and "selective suspend" in t]
        self.assertEqual(len(warn), 1)
        self.assertEqual(c["fix"], "usb_suspend")

    def test_usb_drive_with_suspend_off_is_fine(self):
        c = drivecard.card(self.INQ, {}, bus="usb", usb_suspend={"ac": False, "dc": False})
        self.assertTrue(any(k == "ok" and "selective suspend: off" in t for k, t in c["lines"]))
        self.assertNotIn("fix", c)

    def test_internal_drive_or_unknown_setting_says_nothing(self):
        for bus, us in (("sata", {"ac": True, "dc": True}), ("usb", None), (None, {"ac": True, "dc": True})):
            c = drivecard.card(self.INQ, {}, bus=bus, usb_suspend=us)
            self.assertFalse([t for t in self.lines(c) if "selective suspend" in t], (bus, us))
            self.assertNotIn("fix", c)


if __name__ == "__main__":
    unittest.main()


class FixEndpointTests(unittest.TestCase):
    def setUp(self):
        import http.server
        import tempfile
        import threading
        import station_ui
        self.ui = station_ui
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        self.p = [mock.patch.object(station_ui, "library_root", return_value=self.tmp.name),
                  mock.patch.object(station_ui.hostos, "set_usb_suspend",
                                    lambda on: (self.calls.append(on) or True, "USB selective suspend is off"))]
        for p in self.p:
            p.start()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), station_ui.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def post(self, body):
        import json
        import urllib.error
        import urllib.request
        rq = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/drive_fix", data=json.dumps(body).encode(),
                                    headers={"X-Token": self.ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}",
                                             "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_turns_usb_suspend_off(self):
        code, body = self.post({"fix": "usb_suspend"})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(self.calls, [False])

    def test_unknown_fix_is_refused(self):
        code, _ = self.post({"fix": "format_c"})
        self.assertEqual(code, 400)
        self.assertEqual(self.calls, [])
