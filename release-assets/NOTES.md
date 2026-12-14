> [!IMPORTANT]
> New archive layout. The library folder now holds `original\` (the disc exactly as read), `fixed\`, `patched\` and `files\`, plus `logs\` and `play\`. A clean disc gets **one** original copy only; the other folders appear only when they are needed.

### Added
- 🔬 **Deep read engine** (`deepread.py`, `scsi.py`, `cdsector.py`): talks to the drive directly (SCSI pass-through, no admin), reads raw 2352-byte sectors with **C2 error pointers**, and **proves every data sector with its own EDC checksum**, so one clean pass is enough. Damaged sectors are repaired with the disc's own **Reed-Solomon P/Q ECC** (C2 flags used as erasures), then re-read in rounds (slower speeds, approach from earlier sectors, cache busting) and **voted byte by byte**, followed by a bounded brute force over the doubtful bytes. A repair is accepted only when EDC and ECC both check. Read plans: quick, deep, max; time limit for re-reads.
- 🗺️ **Damage impact**: unproven sectors are mapped to the files they belong to (`iso9660.py`), with a plain-English verdict ("not affected" / "these files") in the result card, `READ_REPORT.md` and `read_result.json`. Every step goes to `read_log.jsonl`.
- 🛠️ **Repair from other sources** (`repair.py`): point at a patch, another image, a folder or an archive (ZIP/7z/RAR/CAB/EXE through 7-Zip), or search **archive.org**. A file is used only if every byte the disc read cleanly matches it. Output goes to `fixed\` with `FIXES.md`; the original is never changed.
- ⬆️ **Patched copy** builder: applies an official patch to the disc's files and writes a new ISO (`isowrite.py`) to `patched\` with `PATCHED.md`.
- ▶️ **Mount & Play page**: mount in Windows (no admin), unmount, re-test an image against its hashes, install and play DOS games in **DOSBox Staging** with the CD image (with music) as D: and a private C: per game, run Windows installers, optional **WinCDEmu** for BIN/CUE with music. Helper programs are downloaded from their official releases with pinned SHA-256 / GitHub digests.
- 📄 **Logs page**: daily app log (`logs\cdas-YYYY-MM-DD.log`), session log, read report and the sector-by-sector read log per disc, errors highlighted.
- 🗂️ **Copy files out** of any image instead of re-reading the disc.
- 🎨 New app icon, sector map shows proven / repaired / not proven, new Read → Repair → Music → Verify steps.

### Changed
- "Image" now uses the deep read by default (Settings → Read method). Standard reads and redumper stay available.
- File salvage runs only when an image fails, so a clean disc no longer gets a second copy in `files\`.
- Settings: one library folder, read plan, re-read time limit, eject after reading.

### Fixed
- The "unreadable sectors" at the end of the data track on drives without raw reads (e.g. 302 on Alien Legacy, 300 on Malkari) were not damage: Windows returns no data past the end of the ISO 9660 volume. The deep read reads them directly and proves them.

### Install or update
Download **`CDArchiveStation-0.6.0.msi`** and double-click it (no administrator rights needed).

If the MSI can't be used, run the fallback installer instead:

```powershell
powershell -ExecutionPolicy Bypass -File .\Install-CDArchiveStation-0.6.0.ps1
```

Already installed? **Settings → Updates → Check for updates** in the app does this for you.
