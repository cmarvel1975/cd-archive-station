---
title: CD archiving issues and fixes
app: CD Archive Station 0.9.0
updated: 2026-12-19
---

# CD archiving: every known problem, and what fixes it

> [!NOTE]
> A field guide to what goes wrong when archiving CDs (and the CD side of DVDs), collected from the redump.org
> dumping guides, the AccurateRip / CUETools / EAC communities, archivists' guides and conservation institutes.
> Each problem says **what you see**, **why it happens**, and **what fixes it**, and whether CD Archive Station
> handles it by itself.

**Legend**

| Mark | Meaning |
|:---:|---|
| ✅ | The app handles it automatically |
| 🆕 | New in 0.9.0 (this release) |
| 🛠️ | You do something by hand (the guide says what) |
| ⚠️ | A hardware limit: needs a different drive |
| 🗺️ | On the roadmap, not built yet |

<details>
<summary><b>Contents</b></summary>

1. [Quick triage: the disc won't read](#quick-triage-the-disc-wont-read)
2. [Drive problems](#1-drive-problems)
3. [Damaged discs](#2-damaged-discs)
4. [Disc layouts that trip tools up](#3-disc-layouts-that-trip-tools-up)
5. [Copy protection](#4-copy-protection)
6. [Proving a copy is exact](#5-proving-a-copy-is-exact)
7. [Keeping the archive alive](#6-keeping-the-archive-alive)
8. [The tool landscape](#7-the-tool-landscape)
9. [What 0.9.0 adds](#8-what-090-adds)
10. [Sources](#sources)

</details>

---

## Quick triage: the disc won't read

```mermaid
flowchart TD
    A[Disc in drive] --> B{Drive sees it?}
    B -- No --> B1[Tray closed fully? LG GT50N has no tray motor: push it shut]
    B1 --> B2{Still nothing?}
    B2 -- Yes --> B3[Hold the disc to a light: pinholes or a cloudy foil = disc rot.<br/>Damage at the hub ruins the TOC: try another drive]
    B -- Yes --> C{Read finishes?}
    C -- Stalls / drive stops answering --> C1[App cancels the command and saves what it has.<br/>Unplug/replug the USB drive, then Read damaged parts again]
    C -- Errors --> D{Where?}
    D -- Scattered all over --> D1[Clean: water + a drop of dish soap, wipe from centre outward.<br/>Then Read damaged parts again]
    D -- Repeating spots, same angle --> D2[Chip or crack: turn-by-turn reading recovers the gaps]
    D -- One band near the edge --> D3[CD-R dye fade or edge damage: lower speed, another drive]
    D -- Last sectors only --> D4[Lead-out this drive cannot read: normal on most drives]
    C -- Clean --> E{Proven exact?}
    E -- redump.org match --> OK[VERIFIED]
    E -- AccurateRip / CTDB match --> OK
    E -- No database knows it --> E1[Two identical reads: the best possible without a reference]
```

> [!TIP]
> Before blaming the disc, rule out the drive: a disc that fails at the same sectors in **two different drives**
> is damaged; one that fails in only one drive is a drive problem (or a CD-R the drive dislikes).

---

## 1. Drive problems

| Problem | What you see | Why | Fix | Status |
|---|---|---|---|:---:|
| **Read offset** | Music tracks don't match other people's rips even though nothing is damaged | Every drive model returns audio a fixed number of samples early or late (the LG GT50N: AccurateRip lists its offset) | Correct by the drive's offset. The app takes it from redump.org's match, or now from **AccurateRip's frame-450 checksums**, or from AccurateRip's drive list | ✅ 🆕 |
| **Drive cache** | A re-read "succeeds" but returns the same wrong data | The drive answers from its own memory instead of the disc | Force Unit Access read before each retry, plus a far-away read for drives that ignore it | ✅ |
| **No raw / scrambled reads** | redumper refuses the drive | Most DVD writers (LG GT50N, many laptop drives) can't return raw sectors | Standard reads + rebuild the raw Mode 1 sectors (sync, header, EDC, ECC) exactly | ✅ ⚠️ |
| **No C2 error pointers** | Damaged sectors are found slower | The drive doesn't flag doubtful bytes | Every sector is proven by its own EDC checksum instead | ✅ |
| **Can't read the lead-in/lead-out** | The last few samples of the last music track are silence | Only "overread" drives (Plextor and some others) return data past the lead-out | Harmless for AccurateRip/CTDB (they skip the last 5 sectors); for a redump-perfect dump use an overread drive | ⚠️ |
| **Drive stops answering** | A read hangs for hours | USB drives can wedge on a bad sector | Every command is cancelled 20 s past its time limit; the read is saved and can be continued | ✅ |
| **Slow mode / "controller error"** | 0.01-0.3 MB/s, Windows Event 11 in the System log | Overheating laptop drive, weak USB power, dirty lens | Let it cool, use a rear USB port or a powered hub, clean the lens with a lens-cleaning disc, or use another drive | 🛠️ |
| **Reading too fast** | More errors on worn discs | Wobble and vibration at high speed | The deep read's re-read rounds slow the drive down; worn discs read better at 4-8x | ✅ |
| **Tray won't close** | Disc never mounts | The GT50N slim drive has no tray motor | Push the tray shut by hand; the app says when the tray is open | ✅ 🛠️ |
| **Drive refuses CD-Rs** | A burned disc isn't recognised | Some drives read cheap or faded dyes badly | Try an older CD-only drive or a different brand; read at low speed | 🛠️ ⚠️ |

> [!IMPORTANT]
> **Which drive to buy for "best possible" dumps.** For pressed game and audio CDs, redump.org's
> [drive list](https://wiki.redump.org/) favours Plextor PX-708/716/755/760 and the ASUS BW-16D1HT (with
> custom firmware), and some LG/ASUS Blu-ray drives for raw reads. They read raw sectors, subchannel and past the
> lead-out, which plain DVD writers can't. They sell used for about $40. CD Archive Station's report card in
> **Settings** says what the plugged-in drive can do.

---

## 2. Damaged discs

| Damage | How to tell | What works | Status |
|---|---|---|:---:|
| **Scratches** | Errors scattered along a spiral | Clean, then re-read only the bad sectors. Radial scratches (centre to edge) are far less harmful than circular ones | ✅ 🛠️ |
| **Fingerprints, grease** | Errors in patches | Warm water + a drop of dish soap, rinse, blot dry; wipe **from the centre outward**, never in circles | 🛠️ |
| **Chips and cracks** | Bad spots repeat once per turn | Turn-by-turn reading: measures the turn length and reads the good sectors between the bad spots | ✅ |
| **Deep scratches** | Same sectors fail after cleaning | Professional resurfacing (game shops' machines are best); consumer kits can make it worse | 🛠️ |
| **Disc rot / bronzing** | Pinholes when held to a light, brown or cloudy foil | Read it **now**, slowly, in several drives; save every partial read | ✅ 🛠️ |
| **CD-R dye fade** | Errors grow towards the outer edge | Low speed, different drives; older CD-only drives often read faded CD-Rs best | 🛠️ |
| **Paper labels** | Wobble, disc too heavy, label scrapes the lid | Peel slowly with a damp cloth; never on the shiny side | 🛠️ |
| **Damage near the hub** | Drive doesn't see the disc at all | The table of contents is unreadable; try other drives | ⚠️ |
| **Warped disc** | Loud spin, focus errors | Flatten under weight at room temperature for days; read at 1-4x | 🛠️ |
| **Unrecoverable sectors** | Still bad after every retry | Repair from another copy: byte-proven files from archive.org or your own second disc, never silently | ✅ |

> [!WARNING]
> Never use toothpaste, metal polish or solvents like acetone: they eat the polycarbonate or the label side.
> The label side is the fragile one: the data layer sits just under the print.

<details>
<summary><b>Second-drive merge</b> (roadmap)</summary>

Two drives fail on different sectors of the same scratched disc. Merging two partial reads, sector by sector,
keeping only EDC-proven sectors, often gives a complete image neither drive could make alone. The app's
"Read damaged parts again" already accepts a second drive for a saved read; a full merge view is on the
roadmap. 🗺️

</details>

---

## 3. Disc layouts that trip tools up

| Layout | Example | Pitfall | Status |
|---|---|---|:---:|
| **Mixed mode** (data track 1, music after) | Most 1990s PC games with CD music | Needs BIN/CUE, not ISO; music needs offset correction; the pause before each song (INDEX 00) belongs to that song's file | ✅ 🆕 0.10 pauses measured from the Q subchannel |
| **Music first, data later / several data tracks** | Some PC games (Monsters vs. Aliens) | Imagers that assume data on track 1 fail | 🗺️ (in progress separately) |
| **CD-Extra / Enhanced CD** (music, then data in a 2nd session) | Music CDs with a video or website | The music ends 11,400 sectors before the data starts; a plain ISO copy misses the music, an audio rip misses the data | 🆕 detected and reported; AccurateRip/CTDB IDs handle the session gap |
| **Multisession data discs** | Home-burned CD-Rs added to over time | Only the last session's file system is shown; earlier sessions' files hide | 🆕 session count recorded and flagged |
| **Mode 2 / XA** | PlayStation, Video CD, Photo CD | 2336/2352-byte sectors; ISO tools throw data away | ✅ (deep read) |
| **Hybrid Mac/PC** | Many 1990s CD-ROMs | Windows shows the ISO side only; HFS files are invisible | ✅ the image keeps both; a file copy does not |
| **Hidden track before track 1 (HTOA)** | Some music CDs | Audio in track 1's pregap; most drives can't reach it | ✅ 🆕 0.10: kept at the start of track 1's file (INDEX 00), when the drive reads it |
| **Long file names** | Joliet / Rock Ridge discs | 8.3 names only in naive readers | ✅ |
| **Catalog number, ISRC, CD-Text** | Most pressed music CDs | A BIN/CUE drops them unless asked | 🆕 read from the drive, written into the CUE (CATALOG, ISRC) and the report |
| **Pre-emphasis** | Some 1980s music CDs | A flag in the subchannel; players apply a filter | ✅ 🆕 0.10: from the TOC flags, written as `FLAGS PRE` in the CUE |
| **Subchannel data** (CD+G karaoke, LibCrypt, SafeDisc 2.9+) | Karaoke discs, PAL PS1 games | Lost in plain BIN/CUE | ⚠️ needs raw-reading drive + redumper |
| **GD-ROM, UMD, Wii/GameCube** | Dreamcast, PSP, Nintendo | Proprietary formats | ⚠️ special drives/consoles |

> [!CAUTION]
> **A file copy is not an archive.** Copying files off a disc loses hidden sessions, the other side of hybrid
> discs, boot records, music tracks and copy-protection sectors. The app only falls back to a file copy when no
> image is possible, and labels it FILES_ONLY.

---

## 4. Copy protection

| Protection | Era | What it does to a read | What the app does | Status |
|---|---|---|---|:---:|
| SafeDisc 1-4 | 1998-2008 | Deliberately unreadable sectors (each failed read costs ~10 s) | Predicts the area, skips sectors made unreadable on purpose, stores them redump-style | ✅ |
| LaserLock | 1999-2005 | Laser-burned unreadable ring | Same as SafeDisc; the physical ring can't be imaged | ✅ ⚠️ |
| SecuROM | 1998-2012 | Subchannel and sector-position checks | Data preserved; physical layout noted in the report | ✅ ⚠️ |
| StarForce | 2000-2008 | Measures where sectors physically sit | Data preserved; game's own check rejects a mounted copy | ✅ ⚠️ |
| LibCrypt (PS1 PAL) | 1999-2001 | Bad subchannel Q in chosen sectors | Needs subchannel (.sbi); not possible on plain drives | ⚠️ |
| Audio CD protection (Cactus Data Shield, key2audio) | 2001-2005 | Fake TOC, bad data session | Try a different drive; read as audio only | 🛠️ ⚠️ |
| Ring-PROTECH, ProRing | 2000s | Physical ring | Poorly supported by every tool | ⚠️ |

### CSS-encrypted DVD-Video (optional access-copy plugin)

A CSS-protected disc is no longer rejected during scan. CD Archive Station copies the DVD structure into
movies/<Title>/Disc_01/original/ first, without decryption. If CSS is detected, the MP4 access-copy step
requires the optional libdvdcss runtime and the Movie Library CSS toggle. When enabled, decrypted VOB inputs
are written separately under access_source/; the files under original/ are never modified.

If the runtime is missing, the operation fails with a platform-specific setup hint but retains the completed
original and its pending record. Windows users supply libdvdcss-2.dll (beside the app, in tools/, on PATH,
or by explicit path); Debian/Ubuntu users install libdvd-pkg; macOS users can use brew install libdvdcss.
The runtime is never bundled or downloaded by the app. Sector mapping must be available from the mounted
DVD filesystem; unsupported/unmapped extents fail the access-copy step rather than guessing sector offsets.

The movie manifest, SHA-256 list and log record whether CSS was detected/used, the library, input hashes,
retry totals, failed sector ranges and read substitutions. Any unreadable or substituted preservation sector
keeps the archive in an error state; CSS decryption does not upgrade a damaged original to a clean master.

---

## 5. Proving a copy is exact

```mermaid
flowchart LR
    R[Fresh read] --> A{redump.org<br/>knows the disc?}
    A -- yes, all tracks match --> V[VERIFIED<br/>bit-identical to the reference]
    A -- no --> M{Music tracks?}
    M -- yes --> AR{AccurateRip or CTDB<br/>match every track?}
    AR -- yes, data read twice the same --> V
    AR -- no --> P2
    M -- no --> P2{Two reads identical<br/>and every sector proven?}
    P2 -- yes --> V2[VERIFIED<br/>best proof without a reference]
    P2 -- no --> E[COMPLETED_WITH_ERRORS<br/>report lists every bad sector<br/>and the files it touches]
```

| Proof | Covers | Strength |
|---|---|---|
| **redump.org** | Whole disc, every track, SHA-1 | Strongest: an independent raw dump by a trusted drive |
| 🆕 **AccurateRip** (v1 + v2) | Each music track, from many people's rips | Strong: matching a confidence-10 entry means ten other people got the same bits |
| 🆕 **CUETools DB (CTDB)** | Each music track (CRC32), plus the whole disc | Strong; also knows pressings AccurateRip lacks |
| **EDC per sector** | Each data sector's own checksum | Proves each sector was read as written |
| **Two passes agree** | Whole disc | Rules out random read errors, not systematic ones |
| **Mount test** | File system | Every file present with the right size |

> [!NOTE]
> AccurateRip and CTDB checksums skip the first 5 sectors of the first music track and the last 5 sectors of the
> last one (and CTDB a little more), because drives disagree there. A match is still the accepted proof
> everywhere (EAC, dBpoweramp, CUETools, whipper).

---

## 6. Keeping the archive alive

| Threat | Fix | Status |
|---|---|:---:|
| **Silent file damage (bit rot)** on the archive drive | 🆕 **Library health check**: re-reads every saved file against the SHA-256 written when it was read; LIBRARY_HEALTH.md lists any damage; reminds you every 6 months | ✅ 🆕 |
| One copy only | **3-2-1**: three copies, on two kinds of storage, one somewhere else | 🛠️ |
| **OneDrive "Files On-Demand"** | An archive under OneDrive\Desktop can be turned into cloud-only placeholders; right-click the library folder, **Always keep on this device** | 🛠️ |
| Sync tools rewriting files | Keep masters read-only; the health check catches changes | ✅ |
| FAT32 / exFAT drives | 4 GB file limit (FAT32), corruption on unplug (exFAT); use NTFS or ext4 | 🛠️ |
| Losing the original disc | Store discs upright in jewel cases, 20-50 % humidity, under 23 °C, away from light | 🛠️ |
| Formats going obsolete | BIN/CUE + ISO are open and documented; CHD is a lossless compressed option | ✅ |
| Repairing a damaged archive file | Repair from redump-proven sources or a second copy | ✅ |
| Recovery data (PAR2 / dvdisaster-style) | Extra parity files that repair a damaged image without a second copy | ✅ 🆕 0.10: PAR2 recovery files per disc; Library health check repairs from them |

<details>
<summary><b>How long discs last</b> (Canadian Conservation Institute, temperature and humidity only)</summary>

| Disc | Expected life |
|---|---|
| CD-R, phthalocyanine dye, gold | over 100 years |
| Pressed CD-ROM / audio CD | 50-100 years |
| CD-R, phthalocyanine, silver | 50-100 years |
| CD-R, cyanine or azo dye, silver | 20-50 years |
| DVD+R silver | 20-50 years |
| DVD-R silver | 10-20 years |
| DVD+R DL, most BD-R | 5-10 years |

Bad handling and storage can kill any of them in **2-10 years**. That's why the image, not the disc, is the
archive, and why the image needs its own checks.

</details>

---

## 7. The tool landscape

| Tool | Best at | Platform | How CD Archive Station relates |
|---|---|---|---|
| **redumper** | Raw/scrambled dumps for redump.org on supported drives | Win/Linux/Mac | Used when the drive supports it |
| **MPF** (Media Preservation Frontend) | GUI around redumper/DiscImageCreator/Aaru | Windows | Same goal; the app adds plain-drive support, a library, sharing, play |
| **DiscImageCreator** | Many special formats | Windows | Older alternative to redumper |
| **Aaru** | Many media types, own format | Cross-platform | Not used |
| **EAC / dBpoweramp / CUERipper / whipper** | Secure audio CD ripping with AccurateRip | Win / Linux | Their AccurateRip + CTDB checks are now built in 🆕 |
| **CUETools** | CTDB verify **and repair** of audio rips | Windows | Verify built in; CTDB parity repair 🗺️ |
| **IsoBuster** | Browsing every session/file system, salvage | Windows | Salvage + session detection built in |
| **ddrescue** | Map-file recovery of damaged media | Linux | Same idea as the app's map file and turn-by-turn reads |
| **dvdisaster** | Error-correction data for discs/images | Linux/Win | Same idea; the app uses PAR2 (par2cmdline-turbo) 🆕 |
| **chdman** | Lossless compressed CHD images | All | Used for importing CHDs |

---

## 8. What 0.9.0 adds

- [x] **Music tracks proven without redump.org.** After every read with music tracks, the app asks
      AccurateRip and the CUETools database. A match on every track (with the data track read twice the same)
      makes the disc **VERIFIED**. The report gets a per-track table, the proof file the checksums.
- [x] **Read offset fixed for discs redump.org doesn't know.** Before, their music was saved uncorrected. Now the
      offset comes from AccurateRip's frame-450 checksums (this drive and this pressing), or from the drive's
      entry in AccurateRip's list, and the music files are corrected before they are hashed.
- [x] **🎵 Check music online** in the Library for discs saved before 0.9.0: checks without changing the saved
      files and says at which offset they would match.
- [x] **🩺 Library health check**: finds saved files that changed or went missing on disk, with a report and history.
- [x] **Disc facts kept**: catalog number (barcode), ISRC per music track, CD-Text, number of sessions. Written into
      the CUE (CATALOG / ISRC), the read report and the proof file; a multisession disc gets a warning.
- [x] Recovery data (PAR2) for each saved image (0.10.0)
- [ ] CTDB parity repair of damaged music tracks
- [ ] Merge reads from two drives

---

## Sources

[^redump]: redump.org wiki, *Troubleshooting Problematic Discs* and *Dumping Guide (redumper CLI)*.
[^misty]: Misty De Méo, *The working archivist's guide to enthusiast CD-ROM archiving tools* (2024).
[^ar]: CUETools source (`CUETools.AccurateRip/AccurateRip.cs`, `CDRepair.cs`); leo-bogert/accuraterip-checksum; cdtoc crate (`accuraterip.rs`, `ctdb.rs`).
[^ctdb]: CUETools Database wiki, cue.tools/wiki/CTDB.
[^cci]: Canadian Conservation Institute, *Longevity of Recordable CDs, DVDs and Blu-rays* (CCI Notes 19/1).
[^loc]: Library of Congress, CD-R/DVD-R longevity research; NDSA levels of digital preservation (fixity).

- [redump wiki: Troubleshooting Problematic Discs](https://wikiredump.pages.dev/index.php%3Ftitle=Troubleshooting_Problematic_Discs)[^redump]
- [The working archivist's guide to enthusiast CD-ROM archiving tools](https://www.mistys-internet.website/blog/blog/2024/09/13/the-working-archivists-guide-to-enthusiast-cd-rom-archiving-tools/)[^misty]
- [CUETools source](https://github.com/gchudov/cuetools.net) · [accuraterip-checksum](https://github.com/leo-bogert/accuraterip-checksum)[^ar]
- [CUETools Database](https://cue.tools/wiki/CTDB)[^ctdb]
- [CCI Notes 19/1](https://www.canada.ca/en/conservation-institute/services/conservation-preservation-publications/canadian-conservation-institute-notes/longevity-recordable-cds-dvds.html)[^cci]
- [Library of Congress: CD-R/DVD-R longevity](https://loc.gov/preservation/scientists/projects/cd-r_dvd-r_rw_longevity.html)[^loc]
- [redumper](https://github.com/superg/redumper)
