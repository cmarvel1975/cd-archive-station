# Changelog

All notable changes to **CD Archive Station**. Versions follow [Semantic Versioning](https://semver.org/).

> [!NOTE]
> `MAJOR` = breaking changes to the archive layout or inventory, `MINOR` = new features, `PATCH` = fixes.

## [0.3.0] - 2026-12-13

### Added
- **Output choices:** Auto, ISO (+ WAV for music tracks, BIN/CUE master kept), BIN/CUE, ZIP (BIN/CUE inside, CRC-tested).
- **Drive health check** before every dump: timed test read, stops with `DRIVE_SLOW` below 0.5 MB/s and names CPU-hogging processes.
- **Deep recovery:** up to three refine passes at 8x, 4x and 1x for unreadable sectors.
- **ISO mount test:** mounts the ISO and compares every file name and size with the disc.
- **Fingerprints:** `<disc>.hashes.txt` (size, CRC32, MD5, SHA-1, SHA-256) and a clrmamepro `.dat` per disc.
- Version number shown in the window title.

## [0.2.0] - 2026-12-13

### Added
- **redump.org verification** against the local IBM PC datfile, with automatic audio offset correction (re-split with `--force-offset`).
- Dark-theme GUI: live percentage, speed, ETA, SCSI/C2 tiles, disc map with track layout, redump.org badge, inventory table.
- Stage reporting from the CLI to the GUI.
- Remote control through `gui_command.json`.

## [0.1.0] - 2026-12-13

### Added
- `cdarchive.py` workflow: identify, image with redumper, verify by second read, SHA-256, inventory, reports, auto-eject.
- WinForms GUI with archive tree, editable archive folder, desktop and Start menu shortcuts.
