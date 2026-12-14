"""Unplugging the USB drive made the app switch to an empty Microsoft virtual DVD drive (F:) and save it, so
after the replug it kept saying "the tray is open" for a drive with no tray. The app must keep the owner's real
drive, never save a virtual drive as a fallback, and leave an empty virtual drive for a real one."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

KIND = {"E:": "real", "F:": "virtual", "G:": "real", "H:": None}


def pick(saved, cds, ready=()):
    return station_ui.choose_drive(saved, cds, KIND.get, lambda l: l in ready)


class DriveChoiceTests(unittest.TestCase):
    def test_saved_drive_present_is_kept(self):
        self.assertEqual(pick("E:", ["E:", "F:"]), ("E:", False))

    def test_unplugged_real_drive_falls_back_without_saving(self):
        self.assertEqual(pick("E:", ["F:"]), ("F:", False))

    def test_empty_virtual_drive_gives_way_to_a_real_one(self):
        self.assertEqual(pick("F:", ["E:", "F:"]), ("E:", True))

    def test_virtual_drive_with_a_mounted_image_is_kept(self):
        self.assertEqual(pick("F:", ["E:", "F:"], ready=("F:",)), ("F:", False))

    def test_fresh_install_guess_picks_the_real_drive(self):
        self.assertEqual(pick("D:", ["F:", "G:"]), ("G:", True))

    def test_unknown_kind_counts_as_real(self):
        self.assertEqual(pick("D:", ["F:", "H:"]), ("H:", True))

    def test_virtual_names(self):
        self.assertTrue(station_ui.is_virtual_inquiry({"vendor": "Msft", "product": "Virtual DVD-ROM"}))
        self.assertTrue(station_ui.is_virtual_inquiry({"vendor": "BazisSof", "product": "WinCDEmu"}))
        self.assertFalse(station_ui.is_virtual_inquiry({"vendor": "HL-DT-ST", "product": "DVD+-RW GT50N"}))


if __name__ == "__main__":
    unittest.main()
