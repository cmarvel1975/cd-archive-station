"""Structured recovery records for movie source-file copies."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies


class MovieRecoveryLogTests(unittest.TestCase):
    def test_clean_copy_records_expected_and_actual_size(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mpg"
            target = root / "archive" / "source.mpg"
            recovery_log = root / "archive" / "recovery.jsonl"
            source.write_bytes(b"preserved video bytes" * 300)

            bad = movies.copy_file(str(source), str(target), log=lambda _: None,
                                   recovery_log=str(recovery_log))

            self.assertEqual(bad, 0)
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertFalse(Path(str(target) + ".part").exists())
            records = [json.loads(line) for line in recovery_log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["event"] for r in records], ["file_started", "file_completed"])
            self.assertEqual(records[-1]["expected_bytes"], source.stat().st_size)
            self.assertEqual(records[-1]["actual_bytes"], target.stat().st_size)
            self.assertTrue(records[-1]["size_matches"])
            self.assertEqual(records[-1]["unreadable_sectors"], 0)

    def test_recovery_logging_failure_does_not_abort_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mpg"
            target = root / "archive" / "source.mpg"
            source.write_bytes(b"video" * 100)

            bad = movies.copy_file(str(source), str(target), log=lambda _: None,
                                   recovery_log=str(root / "missing" / "recovery.jsonl"))

            self.assertEqual(bad, 0)
            self.assertEqual(target.read_bytes(), source.read_bytes())


if __name__ == "__main__":
    unittest.main()
