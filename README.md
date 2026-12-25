<div align="center">

# 💿 CD Archive Station

**Preserve, verify, and make usable the contents of optical discs—one disc and multi-disc package at a time.**

![version](https://img.shields.io/badge/version-0.25.2-E8B04B) ![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0F1117) ![engine](https://img.shields.io/badge/engine-deep%20read%20%2B%20redumper-8B5CF6) ![verify](https://img.shields.io/badge/verified-redump.org-22C55E) ![license](https://img.shields.io/badge/license-MIT-F59E0B)

</div>

> [!IMPORTANT]
> CD Archive Station reads discs only. It never writes to a source disc or overwrites an existing preservation image.

## Mission: universal optical-media preservation

CD Archive Station is not limited to PC game CDs or DVD movie conversion. It is intended to preserve the contents of optical discs regardless of source, author, or authoring application:

- Commercial DVD movies, including rare and out-of-print titles.
- Home-authored DVDs and videos made with free or commercial authoring software.
- Wedding, funeral, memorial, family-history, photo-slideshow, and other personal keepsakes.
- PC game/software CDs and DVDs, installers, drivers, utilities, bootable media, and custom data discs.
- Audio CDs, mixed-mode discs, VCD, SVCD, CD-ROM, DVD-ROM, DVD-Video, and unknown or hybrid media.

**Preserve first; create access copies second.** Keep the best available original image or exact file-level preservation copy separate from MP4/MKV videos, FLAC/WAV tracks, extracted files, repaired images, patched images, and installed copies. Never silently discard source content or overwrite a preservation master.

### Preservation rules

1. Identify the media, sessions, tracks, filesystems, and content before choosing a workflow. Ask when identification or naming is uncertain.
2. Preserve the best available original representation. ISO is not suitable for every format: audio and mixed-mode discs need track-aware handling such as BIN/CUE where supported.
3. Retain DVD structures (VIDEO_TS, IFO, BUP, VOB), menus, chapters, streams, boot information, metadata, and directory layout wherever readable.
4. Generate convenient access copies separately: DVD video to MP4/MKV, audio tracks to lossless FLAC/WAV, and software/data as preserved files or images.
5. Record hashes, failed sectors/ranges, retries, substitutions, and validation. Never call an archive clean or bit-perfect if bytes were substituted or errors remain.
6. Group multi-disc products and personal packages together. Eject and request the next disc before starting another package.
7. Keep source discs read-only. Preserve original media and report all read limitations accurately.

The detailed product requirements and staged delivery plan are in [docs/UNIVERSAL-OPTICAL-MEDIA-PRESERVATION.md](docs/UNIVERSAL-OPTICAL-MEDIA-PRESERVATION.md). This is the target mission, **not a claim that every listed format is already implemented**. See [ROADMAP.md](ROADMAP.md) for staged implementation.


## ✨ Features

| Area | What it does |
|---|---|
| 🔬 **Deep read** | Raw sectors + C2 error pointers straight from the drive. Every data sector proven by its EDC; damage repaired with the disc's own ECC, re-read rounds and byte voting. Works on drives without scrambled reads. |
| 🎯 **Exact copies** | Raw reads with [redumper](https://github.com/superg/redumper) on drives that support scrambled reads. |
| 🧩 **Repair & patch** | Fill damaged files from a patch, another copy or archive.org, only when every proven byte matches. Build a patched copy with an official patch. |
| ▶️ **Mount & Play** | Mount in Windows, DOSBox Staging with the CD image as D:, WinCDEmu for BIN/CUE with music, image re-test. |
| ✅ **Proof** | redump.org match, AccurateRip and CUETools database (CTDB) match for music tracks, second independent read, ISO mount test, CRC32 / MD5 / SHA-1 / SHA-256 per file. |
| 🧬 **Library health** | Re-checks every saved file against its SHA-256 to catch files damaged on disk (bit rot) while the disc or a backup can still replace them. |
| 🛟 **Recovery files** | PAR2 recovery data (5 % by default) next to every saved image: a file damaged on disk is rebuilt and re-proven against its SHA-256, no second copy needed. |
| 🛡️ **Copy-protection scan** | After a read, [BinaryObjectScanner](https://github.com/SabreTools/BinaryObjectScanner) names the protection on the saved image (SafeDisc with version, SecuROM, StarForce, LaserLock and 150+ more), the same scanner redump.org's MPF uses. |
| 🎚️ **Subchannel track map** | Reads the Q subchannel to find the pause before each song (INDEX 00) so music files are cut where redump.org cuts them; keeps hidden audio before track 1; writes CUE FLAGS for pre-emphasis and digital copy. |
| 🩺 **Drive health check** | Test read before each dump; stops when the drive is crawling and names CPU hogs. |
| 🗺️ **Damage impact** | Names every file an unproven sector touches, in plain English. |
| 💿 **Disc sets** | Say up front how many discs a game has. The station asks for each disc, reads it into the same game as soon as it goes in, ejects it, refuses a disc it already read, and closes the game after the last one. Also on the command line: `cdarchive.py set --package P --title T --discs N`. |
| 🩹 **Patches** | Each game's official patches looked up when it is added (PCGamingWiki, soggi.org, archive.org), virus-checked, installed on Windows or in the game's Wine prefix on Linux. |
| 🎶 **Music as FLAC** | Music tracks of a disc saved as FLAC files with names from MusicBrainz and a playlist; every file decoded again and proven identical to the disc. |
| 🏠 **Home and status bar** | Home shows what is in each library, what was added last and what is running, with one-click Read a disc, Find on archive.org and Play a game. A status bar on every page shows the drive and every running task (read, download, movie, update); everything else keeps working while a disc reads. |
| 🏛️ **Internet Archive Search** | Search archive.org by content (games, applications, operating systems, books, movies, music) and, for software, operating system. Books are found by topic or title (dogs, cats...) as PDF or EPUB. Big files come in parallel pieces from every archive.org server that has them. Each download is resumable, SHA-1 checked and virus checked, then goes into the right library: disc images into the Disc Library (filed like a downloaded game, ready for Mount & Play), books into the Book Library, MP4 videos into the Movie Library, music into the Audio Library. Downloads wait in a queue (Downloads page) and run one at a time, kept across restarts. Results mark what you already have (with an option to hide it), books can be previewed before downloading, results have page numbers, 25/50/100 per page, A to Z or most downloaded order, grouping by kind (technical readouts, rule books...) and copies of one title put together, and lending-only items and cracks are left out (shown dimmed on request, never downloaded). |
| 📚 **Book Library** | Books downloaded from archive.org, with cover, author, year and topics. Search your books, read a PDF right in the app, open an EPUB in your PC's e-book reader, or turn an EPUB into a PDF with one click (uses the browser already on the PC). |
| 🎵 **Audio Library** | Music downloaded from archive.org, one folder per artist and one per album inside it (audio/Artist/Album/01 - Title.mp3), with titles and track numbers from archive.org. Browse artists, then albums, play a song or a whole album in the app or open it in your music player. A whole collection (an archive.org item already sorted into artist and album folders) downloads in one click into one folder named after it, and opens folder by folder. |
| 🎬 **Movies** | Home DVDs, VCDs and SVCDs to AV1 (or HEVC / H.264) MP4s; the main feature and its chapters come from the DVD's own menus. CSS-protected DVDs can optionally use a user-supplied libdvdcss runtime for the MP4 access copy; the original is preserved first and unchanged. |
| 📦 **Output choices** | Auto · ISO (+WAV) · BIN/CUE · ZIP |
| 🖥️ **GUI** | Dark theme, live progress, speed, ETA, error tiles, disc map, inventory, archive browser. |
| 🧾 **Records** | `INVENTORY.csv`, `ARCHIVAL_REPORT.md`, `SESSION_LOG.md`, `READ_REPORT.md`, `read_log.jsonl`, daily app logs. |

> [!TIP]
> Something not reading? [docs/ARCHIVING-ISSUES-AND-FIXES.md](docs/ARCHIVING-ISSUES-AND-FIXES.md) lists every known
> archiving problem, its cause and its fix.

## 🔄 How a disc is archived

```mermaid
flowchart LR
    A[Insert CD] --> B[Identify]
    B --> C[Health check]
    C -->|slow| X[Stop and warn]
    C -->|ok| D[Raw dump]
    D --> E{Errors?}
    E -->|yes| F[Deep recovery]
    E -->|no| G[Split tracks]
    F --> G
    G --> H[redump.org check + offset fix]
    H --> I[Build ISO / BIN-CUE / ZIP]
    I --> J[Verify: 2nd read, mount test, hashes]
    J --> K[Inventory + reports]
    K --> L[Eject, ask for next disc]
```

## 📊 Statuses

| Status | Meaning |
|---|---|
| `VERIFIED` | Matches redump.org, or every check passed with no unreadable sectors. |
| `PROTECTED` | Copy-protected disc (SafeDisc, LaserLock): every file is proven; only the protection area's sectors that are unreadable on purpose are blank, so it can't match redump.org bit for bit. |
| `COMPLETED_WITH_ERRORS` | Image made, but some sectors could not be read or a check failed. |
| `PARTIAL` | Dump stopped early; partial files kept. |
| `FAILED` | Nothing usable was read. |

## 📁 Archive layout

One library folder (Settings → Library folder). A clean disc gets **one** copy, in `original`. The other folders only appear when they are needed.

```text
iso_and_files/
├── INVENTORY.csv · ARCHIVAL_REPORT.md · SESSION_LOG.md
├── logs/                     daily app logs
├── original/<Package>/Disc_01/   the disc exactly as read (never changed)
│   ├── <Package>_Disc_01.cue + (Track NN).bin   raw 2352-byte sectors
│   ├── <Package>_Disc_01.iso                    data track, 2048-byte sectors
│   ├── <Package>_Disc_01.hashes.txt · READ_REPORT.md · read_result.json · read_log.jsonl
├── fixed/<Package>/Disc_01/      only if damage was repaired from another source (FIXES.md)
├── patched/<Package>/Disc_01/    only if you build a patched copy (PATCHED.md)
├── files/<Package>/              only if no image was possible
├── play/<Package>/C/             DOSBox C: drive for installs (archive copies untouched)
├── patches/<Package>/files/     official patches found for the game (patches.json lists them)
├── music/<Package>/Disc_01/      FLAC copies of the disc's music tracks + playlist + music.json
└── movies/<Title>/Disc_01/       home videos (Movie Library page)
    ├── original/                 the disc's files exactly as read (VIDEO_TS, MPEGAV, ...)
    ├── movie/<Title>_Disc_01.mp4 AV1 (or HEVC / H.264) + AAC, with chapters (or numbered parts when split is enabled)
    └── <Title>_Disc_01.hashes.txt · <Title>_Disc_01.log · movie.json
```

## 🚀 Requirements

- Windows 10 or 11, administrator rights (raw drive access).
- Python 3.10+.
- redumper (official GitHub release).
- Optional: redump.org IBM PC datfile in `redump/`.

<details>
<summary>⌨️ Command line</summary>

```powershell
python cdarchive.py inspect
python cdarchive.py image --package Malkari --disc 1 --title "Malkari" --format auto --deep
python cdarchive.py finish --package Malkari
python cdarchive.py report
python cdarchive.py eject
```

</details>

## Optional CSS DVD access copies

CD Archive Station does **not** bundle, download, or install libdvdcss. It is an optional, user-supplied
GPL-licensed runtime used only to create a decrypted input for the MP4 access copy. The DVD's original/
folder is copied first and remains the as-read preservation master; decryption writes separate files under
access_source/. Read errors, retries, failed sector ranges, and SHA-256 hashes are recorded. An archive with
substituted or unreadable source sectors is never described as clean or bit-perfect.

- **Windows:** obtain a compatible libdvdcss-2.dll yourself and place it beside the app/executable, in its
  tools/ directory, or on PATH. Or set the full DLL path in Movie Library → CSS settings.
- **Debian / Ubuntu:** install the distribution's libdvd-pkg package (sudo apt install libdvd-pkg); follow
  the package's setup prompt. The runtime library is normally libdvdcss.so.2.
- **macOS:** install with brew install libdvdcss; the app checks Homebrew's /opt/homebrew/lib and
  /usr/local/lib locations.
- Any platform: set CDAS_LIBDVDCSS to an explicit library path, or use python src/cdarchive.py movie-css
  --enable --library /full/path/to/library. Use --disable to turn the feature off.

DVDCSS_METHOD (key, disc, title), DVDCSS_CACHE, and DVDCSS_VERBOSE can be set through the
Movie Library controls or the process environment. No binary is copied into the MSI, PowerShell installer,
or repository. See THIRD_PARTY_NOTICES.md for the licensing boundary.

## 🗺️ Roadmap

See [ROADMAP.md](ROADMAP.md).

## ⬆️ Updates

```mermaid
flowchart LR
  A[Settings → Updates] --> B[Check for updates]
  B -->|newer release| C[Download installer]
  C --> D{SHA-256 matches GitHub?}
  D -->|no| X[Stop, nothing changed]
  D -->|yes| E[App closes, installer runs]
  E --> F[Window reopens on the new version]
```

> [!TIP]
> No token is needed while the repository is public. For a private fork, add a **fine-grained** token with **Contents: Read only** in Settings.

| Step | Where |
|---|---|
| Build the MSI | `python tools/build_msi.py` (needs `wixl` from msitools) → `dist/CDArchiveStation-<version>.msi` |
| Build the fallback installer | `python tools/build_installer.py` → `dist/Install-CDArchiveStation-<version>.ps1` |
| Release text | `python tools/release_notes.py <version>` |
| Publish | Automatic: bump `VERSION` on `main` and the **Release** workflow publishes `v<version>` with both files |

## 📥 Install

1. Download `CDArchiveStation-<version>.msi` from the latest release.
2. Double-click it. No administrator rights are needed.
3. Start **CD Archive Station** from the Desktop or Start menu. The first start runs a short setup in a window (it may download Python and redumper).
4. **Settings → Updates → Check for updates** keeps it current. No token is needed.

> [!NOTE]
> Silent install for another folder: `msiexec /i CDArchiveStation-<version>.msi /passive INSTALLDIR="D:\cdarchive"`

## 📜 Licence

CD Archive Station is released under the [MIT licence](LICENSE). Helper programs it downloads on first use
(redumper, ProtectionScan, par2, chdman and others) keep their own licences: see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
