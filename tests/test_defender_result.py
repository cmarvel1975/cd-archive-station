"""MpCmdRun exits with 2 both for "threat found" and for "the scan failed" (seen on DigiDesktop:
'CmdTool: Failed with hr = 0x80070002', exit 2). A failed scan must not be reported as a threat."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import safety  # noqa: E402


def run_with(code, out):
    return lambda *a, **k: subprocess.CompletedProcess(a, code, stdout=out.encode(), stderr=b"")


class DefenderResultTests(unittest.TestCase):
    def scan(self, code, out):
        with patch.object(safety, "_mpcmdrun", lambda: "MpCmdRun.exe"), \
                patch.object(safety.subprocess, "run", run_with(code, out)):
            return safety.defender_scan("x.bin")

    def test_clean(self):
        r = self.scan(0, "Scan starting...\r\nScan finished.\r\nScanning x.bin found no threats.\r\n")
        self.assertEqual((r["ran"], r["threat"]), (True, False))

    def test_threat(self):
        r = self.scan(2, "Scan starting...\r\nScan finished.\r\nScanning x.bin found 1 threats.\r\n"
                         "<===========================LIST OF DETECTED THREATS==========================>\r\n"
                         "----------------------------- Threat information ------------------------------\r\n"
                         "Threat                  : Virus:DOS/Test\r\n")
        self.assertEqual((r["ran"], r["threat"]), (True, True))
        self.assertIn("Virus:DOS/Test", r.get("name", ""))

    def test_failed_scan_is_not_a_threat(self):
        r = self.scan(2, "[Failed][0x80070002] The system cannot find the file specified.\r\n"
                         "CmdTool: Failed with hr = 0x80070002. Check MpCmdRun.log for more information\r\n")
        self.assertFalse(r["ran"])
        self.assertIn("0x80070002", r.get("error", ""))

    def test_failed_scan_leads_to_unchecked_not_threat_verdict(self):
        with patch.object(safety, "defender_scan", lambda p: {"ran": False, "error": "hr = 0x80070002"}), \
                patch.object(safety, "circl_lookup", lambda h: {"known": False}), \
                patch.object(safety, "sha256_file", lambda p: "0" * 64):
            v = safety.check("x.bin", None)
        self.assertNotIn("threat", v["verdict"].lower())


if __name__ == "__main__":
    unittest.main()
