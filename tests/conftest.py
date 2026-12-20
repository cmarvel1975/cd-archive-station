"""Keep the test suite offline: reads run by the tests must not download helper programs (ProtectionScan, par2)
or ask MusicBrainz. Tests for those features call their modules directly with fakes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402

cdarchive._cfg.update(protection_scan=False, recovery_percent=0, musicbrainz=False)
