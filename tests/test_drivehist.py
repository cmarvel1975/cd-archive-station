"""Drive speed history on the drive report card: how fast this drive read each saved disc, from what every deep
read already keeps (read_result.json and read_log.jsonl), so older reads count too and nothing new is stored.
A drive that slows down on clean discs over time (a dirty lens, overheating) gets a warning; a damaged disc that
reads slowly does not, because only clean reads count for the trend."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import drivehist  # noqa: E402

GT50N = {"vendor": "HL-DT-ST", "product": "DVD+-RW GT50N", "firmware": "A101"}
DAY = 86400.0
T = 1797837689.2     # 2026-12-21


def result(sectors, seconds, bad=0, drive=GT50N):
    return {"seconds": seconds, "bad_sectors": bad, "drive": drive, "tracks": [{"n": 1, "kind": "data", "sectors": sectors}]}


def fp(t, seconds, c2=0, errors=None):
    return {"t": t, "event": "first_pass_done", "seconds": seconds, "bad": 0, "recovered": c2, "c2_sectors": c2,
            "scsi_errors": errors or {}}


class EntryTests(unittest.TestCase):
    def test_first_pass_speed_from_a_clean_read(self):
        e = drivehist.entry("Age_Of_Myth", 1, result(239848, 232.4), fp(T, 206.8))
        self.assertEqual((e["package"], e["disc"], e["drive"]), ("Age_Of_Myth", 1, "HL-DT-ST DVD+-RW GT50N"))
        self.assertAlmostEqual(e["mbps"], 239848 * 2048 / 206.8 / 1048576, places=3)
        self.assertEqual(round(e["x"]), 15)
        self.assertTrue(e["clean"])
        self.assertEqual(e["hangs"], 0)

    def test_weak_sectors_or_hangs_make_a_read_not_clean(self):
        e = drivehist.entry("Games_Disk_v1", 1, result(295326, 8465.9, bad=50465),
                            fp(T, 3030.5, c2=1771, errors={"unrecovered read error": 37}))
        self.assertFalse(e["clean"])
        h = drivehist.entry("Blue_Shift", 1, result(303704, 4035.4),
                            fp(T, 3990.6, errors={"The drive is not answering any more: unplug it and plug it back in": 6,
                                                  "The drive stopped answering: no reply in 80 s": 1}))
        self.assertEqual(h["hangs"], 7)
        self.assertFalse(h["clean"])

    def test_no_first_pass_event_uses_the_whole_read(self):
        e = drivehist.entry("X", 1, result(100000, 200.0), None)
        self.assertAlmostEqual(e["mbps"], 100000 * 2048 / 200.0 / 1048576, places=3)
        self.assertIsNone(e["t"])

    def test_nothing_usable(self):
        self.assertIsNone(drivehist.entry("X", 1, {"seconds": 0, "tracks": []}, None))
        self.assertIsNone(drivehist.entry("X", 1, None, None))


class LinesTests(unittest.TestCase):
    def reads(self, speeds, start=T):
        """Clean reads, oldest first, one a day, at these first-pass MB/s."""
        out = []
        for i, s in enumerate(speeds):
            secs = 200000 * 2048 / 1048576 / s
            out.append(drivehist.entry(f"G{i}", 1, result(200000, secs + 20), fp(start + i * DAY, secs)))
        return out

    def test_steady_speed_is_ok(self):
        lines = drivehist.card_lines(self.reads([2.3, 2.2, 2.4, 2.3, 2.2]))
        self.assertEqual(lines[0][0], "ok")
        self.assertIn("about 2.3 MB/s", lines[0][1])
        self.assertIn("5 clean discs", lines[0][1])

    def test_a_slowing_drive_is_warned_about(self):
        lines = drivehist.card_lines(self.reads([2.3, 2.4, 2.3, 2.2, 1.1, 1.0]))
        self.assertEqual(lines[0][0], "warn")
        self.assertIn("2.3", lines[0][1])
        self.assertIn("1.1", lines[0][1])
        self.assertIn("lens", lines[0][1])

    def test_a_slow_damaged_disc_does_not_count_as_slowing(self):
        rs = self.reads([2.3, 2.4, 2.3, 2.2])
        rs.append(drivehist.entry("Games_Disk_v1", 1, result(295326, 8465.9, bad=50465),
                                  fp(T + 9 * DAY, 3030.5, c2=1771, errors={"unrecovered read error": 37})))
        self.assertEqual(drivehist.card_lines(rs)[0][0], "ok")

    def test_too_few_clean_reads_for_a_trend(self):
        lines = drivehist.card_lines(self.reads([2.3, 2.2]))
        self.assertEqual(lines[0][0], "info")
        self.assertIn("2 clean discs", lines[0][1])

    def test_recent_hangs_are_warned_about(self):
        rs = self.reads([2.3, 2.4, 2.3, 2.2])
        rs.append(drivehist.entry("Blue_Shift", 1, result(303704, 4035.4),
                                  fp(T + 9 * DAY, 3990.6, errors={"The drive stopped answering: no reply in 80 s": 1})))
        w = [t for k, t in drivehist.card_lines(rs) if k == "warn"]
        self.assertTrue(any("stopped answering" in t and "Blue Shift disc 1" in t for t in w), w)

    def test_recent_reads_newest_first(self):
        lines = drivehist.card_lines(self.reads([2.3, 2.2, 2.4]))
        recent = [t for k, t in lines if t.startswith("Last read")]
        self.assertEqual(len(recent), 1)
        self.assertIn("G2 disc 1", recent[0])

    def test_no_reads(self):
        self.assertEqual(drivehist.card_lines([]), [("info", "Read speed history: no disc read with this drive yet")])


class ScanTests(unittest.TestCase):
    def test_scans_saved_discs_for_this_drive_only(self):
        with tempfile.TemporaryDirectory() as root:
            def disc(pkg, n, res, events):
                d = os.path.join(root, pkg, f"Disc_{n:02d}")
                os.makedirs(d)
                json.dump(res, open(os.path.join(d, "read_result.json"), "w"))
                with open(os.path.join(d, "read_log.jsonl"), "w") as f:
                    for ev in events:
                        f.write(json.dumps(ev) + "\n")
            disc("Age_Of_Myth", 1, result(239848, 232.4), [{"t": T, "event": "sector", "lba": 1}, fp(T, 206.8)])
            disc("Other", 1, result(1000, 10.0, drive={"vendor": "PLEXTOR", "product": "PX-716A"}), [fp(T, 9.0)])
            os.makedirs(os.path.join(root, "Empty", "Disc_01"))
            got = drivehist.scan(root, GT50N)
            self.assertEqual([(e["package"], e["disc"]) for e in got], [("Age_Of_Myth", 1)])

    def test_missing_root(self):
        self.assertEqual(drivehist.scan("/nonexistent/x", GT50N), [])


if __name__ == "__main__":
    unittest.main()


class StationCardTests(unittest.TestCase):
    """The Settings drive card lists the history of the drive it describes."""

    def test_card_includes_the_history_lines(self):
        import station_ui
        from unittest import mock
        with tempfile.TemporaryDirectory() as lib:
            d = os.path.join(lib, "original", "Age_Of_Myth", "Disc_01")
            os.makedirs(d)
            json.dump(result(239848, 232.4), open(os.path.join(d, "read_result.json"), "w"))
            with open(os.path.join(d, "read_log.jsonl"), "w") as f:
                f.write(json.dumps(fp(T, 206.8)) + "\n")
            info = {"inq": dict(GT50N), "caps": {"c2_pointers": True}, "bus": "sata"}
            with mock.patch.object(station_ui, "library_root", return_value=lib), \
                    mock.patch.dict(station_ui.DRIVE_CARDS, {"F:": info}), \
                    mock.patch.object(station_ui, "_offsets", return_value=None):
                c = station_ui.drive_card("F:")
        self.assertTrue(c["ok"], c)
        texts = [t for _, t in c["lines"]]
        self.assertTrue(any(t.startswith("Read speed: about 2.3 MB/s") for t in texts), texts)
        self.assertTrue(any(t.startswith("Last read: Age Of Myth disc 1") for t in texts), texts)
