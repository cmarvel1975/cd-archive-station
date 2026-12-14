# Changelog

All notable changes to **CD Archive Station**. Versions follow [Semantic Versioning](https://semver.org/).

> [!NOTE]
> `MAJOR` = breaking changes to the archive layout or inventory, `MINOR` = new features, `PATCH` = fixes.

## [0.5.3] - 2026-12-14

### Added
- 📦 **MSI installer** `CDArchiveStation-<version>.msi`: per-user, no administrator rights. Installs to `%USERPROFILE%\cdarchive` (or `INSTALLDIR=...`), adds Desktop + Start menu shortcuts. The first start runs `setup.ps1` in a window (Python check, redumper download with SHA-256 check, `config.json`, redump.org database). Upgrades replace older versions; settings, token and archive are never touched, also not by uninstall.
- 🚀 Release workflow builds the MSI (and the one-file PowerShell installer as a fallback) and publishes both on every version bump.

### Changed
- ⬆️ In-app updater installs the MSI (`msiexec /passive`), falling back to the PowerShell installer for releases without one.
- 🌐 Repository is public: update checks need **no token**. The token in Settings is now optional (private repos, higher rate limit).

## [0.5.2] - 2026-12-14

### Added
- 🔑 **GitHub token in Settings.** Paste a fine-grained, read-only token (Contents: Read on `cd-archive-station`). It is stored in `config.json` encrypted with Windows DPAPI for your account, never shown again in the window, and only sent to `api.github.com`.
- ⬆️ **In-app updater.** *Settings → Updates → Check for updates* reads the latest GitHub Release of the private repo. *Install update* downloads the installer, checks its size and GitHub's SHA-256 digest, closes the app, runs the installer (`-NoShortcuts -SkipRedumpDb`, settings and token kept) and reopens the window.

### Changed
- 📦 Installer ships the modern window (`station_ui.py`, `ui/`) and points the shortcuts at it.

## [0.5.1] - 2026-12-14

### Improved
- ⚡ **Faster standard reads.** Data track is read in 128 KB chunks (was 64 KB).
- ✅ **redump.org proves the first read.** The disc is looked up from its TOC before reading; when pass 1 rebuilds to the exact redump.org SHA-1, the second read pass is skipped for that track.
- 🪟 Window fits the screen with no scroll bar (fit-to-window zoom), default size 1280×800.

## [0.5.0] - 2026-12-14

### Added
- 🪟 **Modern interface** (`station_ui.py` + `ui/index.html`): glass look, light/dark theme, live read map, library with folder browser. Runs as a local-only web app (127.0.0.1, per-launch token) in an Edge app window.
- 🔌 `/api/run` remote control (the classic `gui_command.json` file still works).

## [0.4.1] - 2026-12-14

### Added
- 💿 **Standard-read imager** for drives without raw/scrambled reads: cooked ISO, rebuilt raw Mode 1 sectors, offset-corrected audio, redump.org check.
- 📁 **File salvage**: copies every readable file from a disc into the files archive.
- 📦 **Installer**: one self-contained `Install-CDArchiveStation-<version>.ps1`.

### Fixed
- 🧊 Classic GUI never freezes on a hung drive (background drive polling, helper calls with timeouts).

## [0.3.3] - 2026-12-13

### Added
- 🌡️ **Drive watchdog.** Counts Windows `cdrom` Event 11 ("controller error") as a drive-health signal.
  - Before imaging: 3+ errors in 5 minutes, or a read that never returns (hung drive), stops with `DRIVE_HOT` and a cool-down message.
  - During the read: checks every minute; shows a warning banner and records the peak in the disc notes. The read is never killed.
  - GUI: press **IMAGE** again to override for that one disc (remote: `"force": true`).

### Fixed
- ⏱️ PowerShell/WMI helper calls now time out (a hung drive used to freeze identify forever).

## [0.3.2] - 2026-12-13

### Improved
- 💿 **Scratched-disc recovery:** deep mode now runs 4 refine passes (8x → 4x → 2x → 1x), 3× retries on the 1x pass.
- 🛡️ `--refine-sector-mode`: a sector is only replaced when the new read is fully C2-clean.
- 📡 `--refine-subchannel` and `--overread-leadout` (last audio track may now match redump.org).

## [0.3.1] - 2026-12-13

### Fixed
- 🐛 **Data track corrupted by offset correction.** Re-aligning audio to the redump.org offset also shifted the data track, breaking its sector sync (cue showed `MODE0`). Data tracks and the cue are now kept from the native split; only audio is re-aligned. A sync-header check guards it.
- 🎨 redump.org card was clipped: taller card, wrapped text, plain-English summary ("9 of 11 tracks, different: track 1, track 11").
- 🎨 Inventory **Status** / **redump.org** columns were blank and text boxes lost their dark theme (PowerShell `$t` shadowed the theme `$T`).
- 🎨 "Finished: ..." stage text was cut off by the big percentage.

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
