"""A read that leaves real files damaged starts the repair on its own: it searches archive.org (by title and by
redump.org name), proves every candidate byte for byte, virus-checks it and writes the fixed copy. Not in the
middle of a disc set (the next disc goes in), not after Stop or an error, not when only run-out sectors or
non-file sectors are unproven, and not when the owner switched it off."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

DAMAGED = {"status": "COMPLETED_WITH_ERRORS", "impact": {"files": [{"path": "\\DATA1.CAB", "sectors": 2}]}}
NESTED = {"status": "COMPLETED_WITH_ERRORS", "impact": {"files": [{"path": "\\FLT-DS1.ISO", "sectors": 2}]},
          "nested": [{"damaged_files": [{"path": "\\DSIEGE\\OBJECT_1.DSR", "sectors": 2}]}]}
META = {"package": "Icewind Dale", "disc": "1", "title": "Icewind Dale"}


class AutoRepairTests(unittest.TestCase):
    def plan(self, r=DAMAGED, action="image", code=0, stopped=False, meta=META, c=None):
        return station_ui.auto_repair_plan(action, code, stopped, meta, r, c or {})

    def test_damaged_files_start_a_repair(self):
        self.assertEqual(self.plan(), ["repair", "--package", "Icewind_Dale", "--disc", "1", "--auto"])
        self.assertEqual(self.plan(action="refine")[0], "repair")
        self.assertEqual(self.plan(r=NESTED)[0], "repair")

    def test_no_repair_when_nothing_to_do(self):
        self.assertIsNone(self.plan(r={"status": "VERIFIED"}))
        self.assertIsNone(self.plan(r={"status": "FILES_VERIFIED", "impact": {"files": []}}))
        self.assertIsNone(self.plan(r={"status": "COMPLETED_WITH_ERRORS", "impact": {"files": [], "outside": 3}}))
        self.assertIsNone(self.plan(r=None))

    def test_no_repair_after_stop_error_or_other_jobs(self):
        self.assertIsNone(self.plan(stopped=True))
        self.assertIsNone(self.plan(code=6))
        self.assertIsNone(self.plan(action="repair"))
        self.assertIsNone(self.plan(action="salvage"))

    def test_waits_for_the_last_disc_of_a_set(self):
        self.assertIsNone(self.plan(meta={**META, "set_of": 3, "disc": "1"}))
        self.assertIsNotNone(self.plan(meta={**META, "set_of": 3, "disc": "3"}))

    def test_owner_can_switch_it_off(self):
        self.assertIsNone(self.plan(c={"auto_repair": False}))


if __name__ == "__main__":
    unittest.main()
