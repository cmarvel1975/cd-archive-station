# CD cloning technology: what we can borrow, and what to build next

> [!NOTE]
> Research pass of **Dec 20, 2026**, for CD Archive Station after 0.9.0 (PR #37), 0.8.6 (PR #36) and 0.9.1 (PR #38).
> It does **not** repeat the Dec 19 pass ([ARCHIVING-ISSUES-AND-FIXES.md](ARCHIVING-ISSUES-AND-FIXES.md)):
> AccurateRip / CTDB verify, offset correction, library health check, MCN/ISRC/CD-Text are treated as done.
> Research only: no code was changed.

## Contents

1. [The short version](#1-the-short-version)
2. [Ranked feature proposals](#2-ranked-feature-proposals)
3. [Proposal details, mapped to our code](#3-proposal-details-mapped-to-our-code)
4. [The tool landscape in December 2026](#4-the-tool-landscape-in-december-2026)
5. [Code we can reuse, and the licence rules](#5-code-we-can-reuse-and-the-licence-rules)
6. [Things we checked and do not recommend](#6-things-we-checked-and-do-not-recommend)
7. [Sources](#7-sources)

---

## 1. The short version

| | Finding |
|---|---|
| 🥇 | **Read the Q subchannel on the drive we already have.** It is the one big piece of disc "truth" our engines still guess: exact track gaps (INDEX 00), hidden tracks before track 1, pre-emphasis flags, and LibCrypt marks. Plain MMC command, no firmware tricks. |
| 🥈 | **Copy-protection scanning with BinaryObjectScanner** (MIT). It knows 150+ protections by file content; ours knows a handful by file name. It is the same scanner redump's own front-end (MPF) uses, so our proof files would read like a redump submission. |
| 🥉 | **Recovery data (PAR2)** next to every saved image, so the library health check from 0.9.0 can *repair* bit rot instead of only reporting it. |
| 4 | **CTDB parity repair** of damaged music tracks (CUETools' client code is LGPL). |
| 5 | **Audio CD identity**: MusicBrainz disc ID + Cover Art Archive (simple, documented, no key). |
| 6 | **Two-drive / many-pass merge** with per-sector state, borrowing the design of redumper and Rip Rip Hooray! (WTFPL). |
| ⚠️ | **Licence gap:** the repo has **no LICENSE file**, so it is "all rights reserved". That is fine for calling GPL tools as separate programs (we already do with redumper and chdman), but it means **we can't paste GPL code** (redumper, whipper, Aaru, cdrdao, libcdio) into our own files. MIT / BSD / Apache / WTFPL / LGPL code is usable. See [section 5](#5-code-we-can-reuse-and-the-licence-rules). |

```mermaid
quadrantChart
    title Value vs effort (our LG GT50N station)
    x-axis Low effort --> High effort
    y-axis Low value --> High value
    quadrant-1 Plan carefully
    quadrant-2 Do first
    quadrant-3 Nice to have
    quadrant-4 Skip for now
    Q subchannel gaps: [0.45, 0.92]
    Protection scan: [0.25, 0.80]
    PAR2 recovery: [0.30, 0.75]
    CTDB repair: [0.70, 0.62]
    MusicBrainz ID: [0.18, 0.50]
    Two-drive merge: [0.80, 0.70]
    CHD copies: [0.22, 0.35]
    HFS side of Mac discs: [0.40, 0.45]
    Earlier sessions: [0.45, 0.40]
    Game metadata: [0.35, 0.38]
```

---

## 2. Ranked feature proposals

Ranking = value to Shawn's archive × works on the current LG GT50N × effort × licence risk.

| # | Feature | Why it matters | Works on GT50N? | Effort | Reuse / licence | Where in our code |
|:-:|---|---|:-:|:-:|---|---|
| 1 | **Q-subchannel track map** (gaps, HTOA, pre-emphasis, LibCrypt) | Fixes CUE gaps between music tracks; finds hidden audio; redump track split matches more often | 🟡 probe needed (most MediaTek drives return Q) | M | Own code from the MMC spec; algorithm ideas from EAC/cdrdao docs | `scsi.py`, `cooked.py plan_layout()`, `deepread.py`, `audioverify.py` |
| 2 | **Protection scan (BinaryObjectScanner)** | 150+ protections by content (SafeDisc versions, SecuROM, StarForce, CDS…) | ✅ (scans files) | S | ProtectionScan.exe, **MIT** | `deepread.detect_protection()`, `write_submission()`, READ_REPORT |
| 3 | **PAR2 recovery data** per image + repair in Library health | Turns "file damaged" into "file repaired" without a second copy | ✅ | S-M | par2cmdline-turbo exe (**GPL-2**, run as separate program) | `fixity.py` (PR #37), `tools.py`, Library page |
| 4 | **CTDB parity repair** | Fixes up to ~30-75 damaged sectors in music with a ~180 KB download | ✅ | L | CUETools.CTDB / CDRepair (**LGPL**) port to Python | `audioverify.py` (PR #37), `repair.py` |
| 5 | **MusicBrainz disc ID + Cover Art Archive** | Names music CDs and finds covers; CD-Text is often missing | ✅ | S | Own code (documented algorithm); `musicbrainzngs` **BSD-2** optional | `audioverify.py`, `artwork.py` |
| 6 | **Many-pass / two-drive merge with per-sector state** | Scratched discs: combine reads neither drive finishes alone | ✅ (second drive optional) | L | Design from redumper (GPL: ideas only) and Rip Rip Hooray! (**WTFPL**: code OK) | `deepread.py` mapfile, `repair.py`, `cooked.py` |
| 7 | **Drive probe v2**: cache size, accurate stream, C2 honesty, overread | Picks the right read strategy automatically; better report card | ✅ | M | Own code; facts from redumper's drive DB / riprip's cache list | `drivecard.py`, `scsi.caps()` |
| 8 | **Redump-style submission text** (MPF `!submissionInfo` layout) | One click from VERIFIED-unknown disc to a redump.info submission | ✅ | S | SabreTools.RedumpLib (**MIT**) as the field reference | `write_submission()` |
| 9 | **Mac side of hybrid discs** (HFS file list + salvage) | Hybrid Mac/PC CDs: today the Mac files are invisible in salvage and damage reports | ✅ | M | `machfs` (**MIT**, pure Python) | `salvage.py`, `iso9660.py`, `nested.py` |
| 10 | **Earlier sessions' files** (IsoBuster-style) | Multisession CD-Rs hide earlier sessions' files | ✅ | M | Own code | `iso9660.py`, `salvage.py`, `scsi.sessions()` |
| 11 | **CHD as an optional compact copy** | ~40-60 % smaller, emulator-friendly; master stays BIN/CUE | ✅ | S | chdman (already shipped for import) | `imageconv.py`, `tools.chdman()` |
| 12 | **Game facts**: PCGamingWiki fixes, MobyGames | Compatibility tips for Wine/Mount & Play; release info | ✅ | S-M | Web APIs (PCGamingWiki free; MobyGames free non-commercial key) | `wineextras.py`, `artwork.py`, Library |
| 13 | **Hardware path**: OmniDrive-flashed LG/ASUS drive or Plextor + redumper | Full raw dumps: lead-in/out, scrambled, subchannel, redump-grade | ❌ needs another drive | — | redumper already integrated | `drivecard.py` text only |

> [!TIP]
> **Suggested order:** 2 → 3 → 1 → 5 → 8, then 4 and 6. Items 2, 3, 5 and 8 are small and independent; item 1 has
> the biggest effect on correctness but needs a 10-minute probe on the station first.

---

## 3. Proposal details, mapped to our code

### 3.1 Q-subchannel track map 🥇

**What the subchannel is.** Every 2352-byte CD sector carries 96 more bytes of subchannel (P-W). The **Q** channel
says, for every sector: track number, **index** (00 = pre-gap, 01 = track proper, 02+ = sub-indexes), relative and
absolute time, the **pre-emphasis** and copy flags, and occasionally the disc's MCN/ISRC. The TOC only gives where
each track's INDEX 01 starts.

**What we do today.** Our standard engine (`cooked.py`, and `plan_layout()` in PR #36) cuts files at the TOC's
INDEX 01 positions and assumes a 150-sector pre-gap only where the track *type* changes. Gaps between two music
tracks are never measured.

> [!WARNING]
> **Likely correctness issue (please verify on a real disc):** on discs whose music tracks have pre-gaps (common on
> 1990s game CDs: a 2-second silence marked INDEX 00 before each song), redump.org's per-track BINs start at INDEX 00,
> while ours start at INDEX 01. The audio bytes are all there and AccurateRip/CTDB still match (they use INDEX 01
> boundaries), but **per-track SHA-1s and the CUE differ from redump**, so a perfect read can show "not in redump".
> Malkari matched 11/11, so its music probably has no gaps (or the redump split absorbs them); a disc with gaps between songs is the test case.

**How to read it on a plain drive.** MMC `READ CD` (0xBE) has a *sub-channel selection* field: `001b` raw P-W
(96 bytes), `010b` formatted Q (16 bytes). Most MediaTek-based writers (the GT50N is one) return Q with audio
sectors; some also with data sectors. Plan:

- [ ] **Probe** (`scsi.py`): `read_cd(lba, 1, sub="q")` / `sub="raw"` on a data sector and an audio sector; add the
      result to the drive report card. Deinterleave raw P-W to get Q; check Q's CRC-16 (CCITT, inverted).
- [ ] **Gap finder**: for each music track, binary-search backwards from INDEX 01 for the first sector whose Q says
      `index 00` of that track (EAC's "gap detection" idea; ~20 reads per track). Q-CRC failures are retried.
- [ ] **CUE / split**: write `INDEX 00` + `INDEX 01` per track and cut music BINs at INDEX 00, redump-style. Keep
      AccurateRip/CTDB on INDEX 01 boundaries (already correct in `audioverify.py`).
- [ ] **HTOA**: if track 1 is audio and its INDEX 01 is past 00:02:00, report a hidden track and try to read it
      (many drives refuse sectors before LBA 0; report honestly when they do).
- [ ] **Pre-emphasis**: Q control bit 0 → `FLAGS PRE` in the CUE and a line in the report (closes a ⚠️ row in the
      issues guide).
- [ ] **LibCrypt / SecuROM marks** (raw P-W only): sectors whose Q-CRC is *consistently* wrong at known LibCrypt
      positions → write a `.sbi`/`.sub` and flag. Only if the probe shows raw P-W works.

**Reuse.** No copying needed: the MMC-6 spec and redump's wiki describe the layout. whipper, cdrdao, redumper and
libcdio are GPL, so read them for behaviour, don't copy code.

### 3.2 Copy-protection scan with BinaryObjectScanner 🥈

[BinaryObjectScanner](https://github.com/SabreTools/BinaryObjectScanner) (formerly BurnOutSharp, **MIT**) is a C#
library plus a `ProtectionScan` command-line app. It checks file *contents* (executable signatures, version strings)
and paths, for SafeDisc/SafeCast with versions, SecuROM, StarForce, LaserLock, CD-Cops, Cactus Data Shield,
Alpha-ROM, TAGES, ProtectDisc, plus packers. MPF, redump's own front-end, fills the "Copy Protection" field from it.

| Today (`deepread.detect_protection`) | With ProtectionScan |
|---|---|
| ~6 protections, by marker file names | 150+ protections, by content |
| SafeDisc version from `00000001.TMP` / secdrv | Versions for most families |
| Used to plan which sectors to skip | Still used for that, plus the report and submission |

- [ ] `tools.py`: fetch the pinned ProtectionScan release (SHA-256 checked), like redumper and chdman.
- [ ] After a read: mount the ISO (or scan the salvage folder) → `ProtectionScan <path>` → parse → `protection` in
      `music_check.json`-style `protection_scan.json`, READ_REPORT "Copy protection" section, `submission.json`.
- [ ] Keep our own fast name check **before** the read: it is what decides the protection-area skip plan.

> [!CAUTION]
> ProtectionScan opens and parses executables from the disc. It only reads them, but run it with a timeout and on
> the saved copy, never on the original drive during a read.

### 3.3 PAR2 recovery data 🥉

The 0.9.0 health check (`fixity.py`) can say a BIN changed; it cannot fix it. PAR2 (Reed-Solomon recovery blocks)
can, without a second copy.

| Option | Licence | Notes |
|---|---|---|
| **[par2cmdline-turbo](https://github.com/animetosho/par2cmdline-turbo)** ✅ recommended | GPL-2 (separate exe) | Drop-in par2cmdline, much faster (SIMD), Windows/Linux builds |
| [dvdisaster](https://github.com/speed47/dvdisaster) (maintained fork) | GPL-3 (separate exe) | RS01/RS03 `.ecc` per image, CLI + `--json`; works at image level, also reads discs adaptively |
| `reedsolo` (Python) | Public domain | Too slow for 700 MB images |

- [ ] Setting: **Recovery data: off / 5 % / 10 %** (default 5 %: ~35 MB per CD).
- [ ] After VERIFIED: `par2 create -r5 -n1 <base>.par2 <all BINs + CUE + ISO>` in the disc folder.
- [ ] `fixity.py`: on a hash mismatch, `par2 verify` → offer **Repair from recovery data**; re-hash after repair.
- [ ] Mark `.par2` files as derived (not part of the master) in the hashes file and the library view.

### 3.4 CTDB parity repair

CTDB stores a ~180 KB recovery record per pressing; it fixes one continuous bad stretch of about 30-40 sectors
(up to ~75 on popular discs). The client code (`CUETools.CTDB`, `CDRepair`) and the server are **LGPL**; database
contents are public domain.

- [ ] Port `CDRepair` syndrome calculation and decoding to a new `src/ctdbrepair.py` (keep it as its own LGPL module
      with the notice, so the rest of the app is unaffected).
- [ ] Fetch parity with the CTDB lookup we already do in PR #37 (`audioverify.py`, add parity request).
- [ ] Only offer repair when the repaired track then matches AccurateRip or CTDB CRC: never silent.

### 3.5 Audio CD identity: MusicBrainz + Cover Art Archive

- [ ] MusicBrainz disc ID = SHA-1 of first/last track + 100 offsets, custom Base64. ~25 lines; the PR #37 tests
      already check AccurateRip/CTDB IDs the same way.
- [ ] `GET https://musicbrainz.org/ws/2/discid/<id>?inc=artists+recordings` (1 request/s; generic User-Agent, no
      personal details) → album, artist, track titles, release year.
- [ ] Cover: `https://coverartarchive.org/release/<mbid>/front` into `artwork.py` (today: Wikipedia lead image).
- [ ] Fallback order: CD-Text (0.9.0) → MusicBrainz → GnuDB (CDDB ID; needs a hello string, use a generic one).

> [!NOTE]
> `python-discid` is LGPL-3 and needs the native libdiscid; computing the ID ourselves avoids both.

### 3.6 Many-pass / two-drive merge

What the leaders do:

| Tool | Idea worth taking |
|---|---|
| **redumper** | "Sample-granular dump state for incremental refinement across multiple drives": every run improves the same dump |
| **Rip Rip Hooray!** (WTFPL) | Quick passes; keeps every sample's state and how many reads *agreed*; stops when good enough; forward / backward / alternating read order |
| **ddrescue** | Map file of proven / failed / untried ranges (we already write one) |

- [ ] A `state` file per disc (bitmap: unread / EDC-proven / C2-clean / agreed-N-times), loaded by every engine.
- [ ] **Read again with another drive** writes into the same state; data sectors accepted on EDC, music sectors
      when two reads agree (or AccurateRip/CTDB later match).
- [ ] Backward reading for the last pass (drives that fail forward over a scratch sometimes succeed backward).

### 3.7 Drive probe v2

- [ ] **Cache size**: time a re-read of a just-read sector vs. one far away (EAC/riprip approach); store, and size
      `bust_cache()` from it instead of a fixed distance.
- [ ] **C2 honesty**: read a known-good audio stretch; drives that flag C2 on clean data (or never flag) are marked
      "C2 not trusted" so EDC-only proof is used.
- [ ] **Overread**: try READ CD at lead-out + 1..10 in audio mode; report "can read past the end" (for the last
      music track's final samples).
- [ ] Subchannel probe from 3.1.

### 3.8 Redump-style submission text

`write_submission()` already writes `<base>.submission.json` with what redump asks for. Adding a
`!submissionInfo.txt` in MPF's layout (fields per SabreTools.RedumpLib, MIT) makes a new redump.info submission a
copy-paste. Our GT50N dumps can't be **new** redump entries (drive not accepted), but they can be **verifications**
of existing ones only with a raw-reading drive, so this pays off together with item 13.

### 3.9 Mac side of hybrid discs

[`machfs`](https://github.com/elliotnunn/machfs) (MIT, pure Python) reads HFS volumes. A hybrid disc's HFS
partition map starts at sector 0 (Apple Partition Map) or the HFS MDB at byte 1024.

- [ ] `iso9660.py`: detect APM / HFS signature in the saved image.
- [ ] Salvage and damage tracing (`nested.py` pattern) for the HFS side: which Mac files a bad sector hits.
- [ ] Report: "Hybrid Mac/PC disc: 312 Mac files kept in the image (salvage copy holds the PC side only)".

### 3.10 Earlier sessions' files

For each session from `scsi.sessions()`, look for a PVD at session start + 16 and list that file system's files
that the last session no longer references (IsoBuster's "previous sessions" view). Salvage copies them into
`files\<Game>\Disc_NN\_session1\`.

### 3.11 CHD as an optional compact copy

`chdman createcd -i disc.cue -o disc.chd` (we already ship chdman for imports). Keep BIN/CUE as the master; CHD is
a derived copy for emulators and space. Verify by `chdman extractcd` + SHA-1 compare against the master after
creation. CHD does not keep our separate per-track BIN names, so redump proof stays on the BIN/CUE.

### 3.12 Game facts

| Source | Access | Use |
|---|---|---|
| **PCGamingWiki** (MediaWiki Cargo API) | Free, no key; content CC BY-NC-SA | Fixes, widescreen/compat notes → `wineextras.py` suggestions |
| **MobyGames** API | Free key for not-for-profit use; 360 requests/hour, ≤1/s | Release date, publisher, platform, covers |
| IGDB | Free Twitch client ID + secret | Alternative to MobyGames |

---

## 4. The tool landscape in December 2026

| Tool | What's new / notable | Licence | Our relation |
|---|---|---|---|
| **[redumper](https://github.com/superg/redumper)** | Default for redump submissions; sample-granular incremental dumps across drives; raw subchannel stored uncorrected; Q-based track split; protection analysis; DVD/BD/GameCube/Wii with OmniDrive; GD-ROM with SpiralDrive firmware; `--list-all-drives` | GPL-3 | Integrated (pinned **b779**: check for a newer build) |
| **[OmniDrive](https://github.com/RibShark/OmniDrive)** | Custom firmware for MediaTek MT1959 LG/ASUS drives (BU40N slim firmware "should work with all slim drives", BW-16D1HT): lead-in/out, raw 2352 reads, FUA, GameCube/Wii/Xbox | see repo | Makes a ~$40-80 drive redump-capable with redumper |
| **[MPF](https://github.com/SabreTools/MPF)** | UI/CLI over redumper/Aaru/DIC, protection scan, submission info, `MPF.Check` for existing dumps | MIT | Same goal; good field reference |
| **[BinaryObjectScanner](https://github.com/SabreTools/BinaryObjectScanner)** | Protection/packer scanner, `ProtectionScan` CLI | MIT | **Proposal 2** |
| **[DiscImageCreator](https://github.com/saramibreak/DiscImageCreator)** | Many special formats; Windows | Apache-2.0 | Not needed with redumper |
| **[Aaru](https://github.com/aaru-dps/Aaru)** | Huge format coverage, own `.aaruf` format | GPL-3 | Not used |
| **[Rip Rip Hooray!](https://github.com/Blobfolio/riprip)** | Recovery-focused audio ripper, per-sample state, C2 + subchannel sync, AR/CTDB | WTFPL | Design for proposal 6 |
| **[whipper](https://github.com/whipper-team/whipper)** | Python secure audio ripper (uses cdrdao for gaps) | GPL-3 | Ideas only |
| **[cdrdao](https://github.com/cdrdao/cdrdao)** | `read-toc` gap/index detection, `.toc` with subchannel | GPL-2 | Ideas only |
| **[libcdio-paranoia](https://github.com/libcdio/libcdio-paranoia)** | Jitter correction | GPL-3 | Obsolete for accurate-stream drives |
| **[CUETools](https://github.com/gchudov/cuetools.net)** / [CTDB](https://cue.tools/wiki/CTDB) | Verify + parity repair | LGPL (CTDB client/server) | Verify done; **proposal 4** |
| **[dvdisaster](https://github.com/speed47/dvdisaster)** (fork) | Maintained again: Windows builds, CLI-only, `--json`, `--pause-after-errors` | GPL-3 | Alternative for proposal 3 |
| **[par2cmdline-turbo](https://github.com/animetosho/par2cmdline-turbo)** | Fast PAR2 | GPL-2 | **Proposal 3** |
| **chdman** (MAME) | CHD create/extract | MAME: BSD-3 / GPL-2 mix | Import done; **proposal 11** |
| **[libdiscid](https://github.com/metabrainz/libdiscid)** | MusicBrainz disc ID | LGPL-2.1 | Write our own (proposal 5) |
| **[machfs](https://github.com/elliotnunn/machfs)** | HFS read/write in Python | MIT | **Proposal 9** |
| **[pycdlib](https://github.com/clalancette/pycdlib)** | ISO9660/Joliet/RR/UDF in Python | LGPL-2.1 | Our `iso9660.py` covers what we need |
| **[rcheevos](https://github.com/RetroAchievements/rcheevos)** | Console disc hashes | MIT | Only if console discs become a goal |

<details>
<summary><b>Subchannel, C2 and offsets in one page</b></summary>

| Term | What it is | Who needs it | Plain-drive support |
|---|---|---|---|
| **Read offset** | Fixed sample shift per drive model | Music proof | ✅ done (0.9.0) |
| **Write offset** | Shift of the pressing itself; data tracks show it in scrambled reads | redump-perfect mixed-mode | ❌ needs scrambled reads |
| **C2 pointers** | Drive's "this byte may be wrong" flags (294 bytes/sector) | Faster damage finding | ✅ GT50N has C2 (deep read) |
| **Q subchannel** | Track/index/time/flags per sector | Gaps, HTOA, pre-emphasis, LibCrypt | 🟡 probe (proposal 1) |
| **Raw P-W (96 B)** | All 8 subchannels | CD+G, SecuROM/LibCrypt patterns | 🟡 probe |
| **Lead-in / lead-out** | Areas outside the program | Full redump dumps | ❌ needs Plextor/OmniDrive |
| **Scrambled reads** | Raw sectors before descrambling | Data-track write offset, protection | ❌ needs Plextor/OmniDrive |

</details>

---

## 5. Code we can reuse, and the licence rules

> [!IMPORTANT]
> **The repo has no LICENSE file.** Today the code is "all rights reserved", and Shawn plans to hand the app to
> people. Two consequences:
> 1. **GPL code may not be copied into our files** unless the whole app becomes GPL. Calling a GPL program as a
>    separate executable (redumper, chdman, par2, dvdisaster) is fine: ship its licence text and a link to its
>    source alongside it.
> 2. **We should add a LICENSE and a THIRD_PARTY_NOTICES.md** listing every bundled tool (redumper GPL-3, chdman
>    BSD-3/GPL-2, any new ones) with source links. Worth checking that the installer already ships redumper's licence.

| Licence | Copy code into our files? | Run as a separate program? | Examples |
|---|:-:|:-:|---|
| MIT / BSD / Apache-2.0 / WTFPL / public domain | ✅ keep the notice | ✅ | BinaryObjectScanner, RedumpLib, MPF, machfs, rcheevos, riprip, DiscImageCreator, reedsolo, musicbrainzngs |
| LGPL | ✅ as its own module with notice, user can replace it | ✅ | CTDB client, pycdlib, libdiscid |
| GPL-2 / GPL-3 | ❌ (ideas and specs only) | ✅ with licence + source link | redumper, whipper, Aaru, cdrdao, libcdio, par2cmdline, dvdisaster |
| Web data | Terms of each service | — | MusicBrainz data CC0 (core); PCGamingWiki CC BY-NC-SA; MobyGames non-commercial key; CTDB data public domain |

---

## 6. Things we checked and do not recommend

| Idea | Why not |
|---|---|
| Switching engines to DiscImageCreator or Aaru | redumper is now redump's default and already integrated; neither helps the GT50N |
| cdparanoia-style jitter correction | Modern drives are "accurate stream"; AR/CTDB proof already covers it |
| Recreating physical protection (DPM, twin sectors, rings) | Not storable in BIN/CUE; redumper's raw subchannel + MDS/DPM is the only partial route and needs special drives |
| Flashing the GT50N | Not an MT1959 drive (OmniDrive targets BU40N/BW-16D1HT-class); risk of bricking. The drive card's rule "never suggest firmware" stays |
| CHD as the master format | Loses our per-track redump proof; keep it as a derived copy |

---

## 7. Sources

- redumper README and features: https://github.com/superg/redumper
- OmniDrive firmware: https://github.com/RibShark/OmniDrive · coverage: https://www.notebookcheck.net/OmniDrive-turns-PC-Blu-ray-drives-into-legal-retro-game-dumpers.1308067.0.html
- MPF: https://github.com/SabreTools/MPF · BinaryObjectScanner: https://github.com/SabreTools/BinaryObjectScanner · RedumpLib: https://github.com/SabreTools/SabreTools.RedumpLib
- Rip Rip Hooray!: https://github.com/Blobfolio/riprip
- CUETools / CTDB: https://cue.tools/wiki/CTDB · https://github.com/gchudov/cuetools.net
- dvdisaster fork: https://github.com/speed47/dvdisaster · par2cmdline-turbo: https://github.com/animetosho/par2cmdline-turbo
- DiscImageCreator: https://github.com/saramibreak/DiscImageCreator · Aaru: https://github.com/aaru-dps/Aaru/releases
- whipper: https://github.com/whipper-team/whipper · cdrdao: https://github.com/cdrdao/cdrdao · libcdio-paranoia: https://github.com/libcdio/libcdio-paranoia
- libdiscid: https://github.com/metabrainz/libdiscid · python-discid: https://github.com/JonnyJD/python-discid
- machfs: https://github.com/elliotnunn/machfs · pycdlib: https://github.com/clalancette/pycdlib · rcheevos: https://github.com/RetroAchievements/rcheevos
- MobyGames API terms: https://mobygames.com/info/api
- chdman manual: https://www.mankier.com/1/chdman
- redump drive compatibility (mirror): https://wikiredump.pages.dev/index.php%3Ftitle=Optical_Disc_Drives:_CD_Compatibility_Technical_Details
- Licences were read from each repository's LICENSE/COPYING file on Dec 20, 2026; PyPI metadata for machfs, musicbrainzngs, reedsolo, pycdlib.

---

## 8. Expanded repository survey and engineering decisions

The survey covered project repositories and upstream documentation discoverable through GitHub search. It is not possible to guarantee every repository on GitHub was examined; this section records the primary projects with direct relevance and what we verified in their source trees.

| Project | Verified purpose | License checked | Best use in CD Archive Station | Decision |
|---|---|---|---|---|
| [redumper](https://github.com/superg/redumper) | Raw optical dumping, C2/SCSI recovery, incremental refinement, subchannel, CD/DVD/BD | GPL-3.0 | Primary raw dump engine when drive capabilities match | Keep as separate executable; already integrated |
| [DiscImageCreator](https://github.com/saramibreak/DiscImageCreator) | CD/GD/DVD/HD-DVD/BD and selected console disc dumping | Apache-2.0 | Optional secondary dump engine, especially Windows and specialized drives | Candidate for a future engine adapter; no code copied |
| [Aaru](https://github.com/aaru-dps/Aaru) | Broad media acquisition, image identification, conversion, comparison, verification | GPL-3.0 core; inspect component/plugin licenses individually | Image inspection/conversion and additional media families | External process only after Windows packaging and format compatibility proof |
| [MPF](https://github.com/SabreTools/MPF) | C# frontend for redumper, Aaru, DiscImageCreator | MIT | UX, engine selection, job orchestration, logs, output layout | Study interaction patterns; no direct code port planned |
| [BinaryObjectScanner](https://github.com/SabreTools/BinaryObjectScanner) | Protection, packer, and archive signature scanner | MIT | Better identification/reporting of software disc contents | Keep as separately invoked scanner; already referenced in project |
| [Whipper](https://github.com/whipper-team/whipper) | Secure CD-DA ripping based on morituri | GPL-3.0 | Audio ripping workflow, drive offset, AccurateRip and metadata patterns | Separate executable or behavioral reference only |
| [cyanrip](https://github.com/cyanreg/cyanrip) | Cross-platform secure CD audio ripper with pregaps, mixed-mode data tracks, AccurateRip, covers | License file not confirmed in this pass | Gap handling, audio metadata and damaged-track verification | Use as behavior reference; no source copied |
| [CUETools](https://github.com/gchudov/cuetools.net) | CUE-aware lossless conversion, AccurateRip and CTDB processing | License not confirmed in this pass | Audio image conversion and CTDB repair research | Existing checksum integration remains; future CTDB repair needs a license-reviewed implementation |
| [dvdisaster](https://github.com/speed47/dvdisaster) | Image-level Reed-Solomon ECC protection and recovery | GPL-family; verify exact release license | Create/verify ECC data for healthy images before deterioration | Optional archival protection; cannot reconstruct data never captured |
| [libarchive](https://github.com/libarchive/libarchive) | ISO9660 and archive reading/writing | BSD-2-Clause family | Read-only inspection/extraction where the current parser lacks a filesystem feature | Consider as a library only with platform/build tests |
| [WinCDEmu](https://github.com/sysprogs/WinCDEmu) | Windows virtual CD/DVD/BD mounting of common image formats | LGPL-3.0 | Mount ISO, CUE, NRG, MDS/MDF, CCD, IMG | Existing Mount & Play integration is the right boundary |
| [bchunk](https://github.com/hessu/bchunk) | BIN/CUE conversion to ISO/track files | GPL-2.0 | Conversion reference for sector/track handling | Do not copy into MIT source; current imageconv owns conversion |
| [GNU ddrescue](https://www.gnu.org/software/ddrescue/) | Mapfile-based recovery of block-readable media | GPL-3.0 | Staged recovery of data-disc block devices on compatible OSes | Not an audio-CD extractor; evaluate only as an optional separate engine |

### Licence notes (re-checked Dec 20, evening)

DiscImageCreator is Apache-2.0 (its LICENSE file; sections 4 and 5 above already said so; only the
2026-12-20 design spec called it GPL-family). Aaru and whipper are GPL-3.0; MPF and BinaryObjectScanner are MIT;
WinCDEmu is LGPL-3.0; cyanrip is LGPL-2.1 (LICENSE.md). CUETools still has no licence file at the repository root,
so nothing is ported from it: CTDB parity repair stays a separate-program or clean-room question.

### Format handling and cloning rules

- ISO 9660 / Joliet / UDF: ISO is a filesystem image, not a universal optical-disc clone. A data-only ISO can omit audio tracks, pregaps, subchannel, lead-in/out, and some session structure. DVD-Video commonly uses UDF/ISO bridge layouts; preserve VIDEO_TS and full image where possible.
- BIN/CUE: Keep the CUE and every referenced BIN/WAV file together. Track modes and INDEX 00/01 boundaries are essential. Do not mount a BIN as if it were a standalone ISO when a CUE exists.
- CCD/IMG/SUB: CloneCD's CCD descriptor carries track layout; IMG is payload and SUB may carry subchannel. Preserve all companions even if a virtual drive can mount only the CCD/IMG pair.
- MDS/MDF: MDS is the descriptor and MDF is the payload. Never select an orphan MDF as a mountable image.
- NRG: Nero image contains track metadata internally; preserve the original NRG as the master if it is the source. A converted BIN/CUE is a derivative and may not retain every proprietary metadata field.
- CHD: Compressed archival/container format used heavily by MAME. Keep CHD as the imported source where possible; converting to BIN/CUE is a derivative and must be validated against track data.
- ECM: ECM is a compressed encoding of sectors, not a normal mountable image. Decode to a derivative before mounting.
- Audio CD: Secure extraction must account for drive read offsets, jitter, cache behavior, pregaps, pre-emphasis, and AccurateRip/CTDB confidence. A file hash alone does not prove the rip is correct.
- Damaged media: Use multiple read passes and, where available, a second drive. Record bad ranges and retries. Different drives can read different marginal sectors. A clean playback or file-system listing does not prove an exact clone.

### Practical next steps by value

1. Complete native descriptor selection and Mount & Play routing for CUE, CCD, MDS, NRG, ISO and IMG; keep companion-file validation explicit.
2. Add a capability probe/report for each drive (raw read, C2, Q subchannel, audio offset, cache behavior, lead-in/out support) and only expose engine modes that the drive can perform.
3. Add an incremental recovery map that records each sector's state and allows safe continuation after interruption; merge independent reads only when their checksums/EDC/ECC evidence agree.
4. Add an audio-specific workflow that stores a full track-aware image and lossless FLAC/WAV access copies, with gaps and offset metadata.
5. Parse DVD IFO title/program-chain metadata before selecting a main feature; retain the entire VIDEO_TS source tree.
6. Add optional pre-deterioration ECC recovery data for archival masters, clearly distinguishing it from recovery of already damaged source media.
7. Add two independent storage copies and periodic fixity verification. A single external disk is not a preservation strategy.

### Sources and technical references

- [NIST SP 500-252: Care and Handling of CDs and DVDs](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication500-252.pdf)
- [Canadian Conservation Institute: Error Analysis and File Recovery](https://www.canada.ca/en/conservation-institute/services/conservation-preservation-publications/canadian-conservation-institute-notes/error-analysis-file-recovery.html)
- [GNU ddrescue manual](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html)
- [dvdisaster user manual](https://dvdisaster.jcea.es/downloads/manual.pdf)
- [Microsoft IMAPI disc formats](https://learn.microsoft.com/en-us/windows/win32/imapi/disc-formats)
- [Microsoft IMAPI overview](https://learn.microsoft.com/en-us/windows/win32/imapi/about-imapi)
- [WinCDEmu supported formats](https://wincdemu.sysprogs.org/)

---

## 9. Where things stand after 0.13.0 (Dec 20, evening review)

Releases 0.10.2 to 0.12.2 and PR 50 were written by another assistant. This review read every change, ran the
full suite (568 passed, 9 skipped on main) and checked one thing live on the station.

| # | Proposal | State |
|---|---|---|
| 3.1 | Q-subchannel track map | ✅ 0.10.0 (`subq.py`); GT50N support not yet seen on a real disc |
| 3.2 | Copy-protection scan | ✅ 0.10.0 (`protscan.py`) |
| 3.3 | PAR2 recovery data | ✅ 0.10.0 (`recovery.py`) |
| 3.5 | MusicBrainz + Cover Art Archive | ✅ PR 41 (`musicbrainz.py`) |
| 3.8 | Redump-style submission text | ✅ PR 41 (`<base>.submissionInfo.txt`) |
| 3.11 | CHD compact copy | ✅ 0.13.0 (`chdcopy.py`): kept only after `chdman verify` and a byte-for-byte round trip |
| — | Mount CCD/MDS/NRG/IMG images | ✅ 0.12.0; 0.13.0 stops the Linux cache from keeping a full BIN per mounted image |
| — | Movie copy recovery log | ✅ 0.13.0 (PR 50, `recovery.jsonl`) |
| 3.4 | CTDB parity repair | ⏳ open; blocked on CUETools' licence and on a reachable CTDB server for testing |
| 3.6 | Many-pass / two-drive merge | ⏳ open; next by value for damaged discs |
| 3.7 | Drive probe v2 (cache, C2 honesty, overread) | ⏳ open |
| 3.9 / 3.10 | Mac side of hybrids / earlier sessions | ⏳ open; low value for PC game discs |
| 3.12 | Game facts (PCGamingWiki) | ⏳ open |

Bugs found in 0.11.0 to 0.12.2 and fixed in 0.13.0:

- **Tray menu froze on its first tick.** `Get-DiskImage` with no `-ImagePath` prompts for one; in the hidden tray
  window that prompt never ends. Confirmed on DigiDesktop (PowerShell reports the job "blocked waiting for user
  interaction"). The tray now asks per CD-ROM volume and its 2.5-second timer no longer touches the disks.
- **A busy station could be force-closed.** A second launch gave the running copy 2 seconds to answer, then
  `recover_stale_copy()` stopped it. It now waits up to 20 more seconds first.
- **Mount cache kept growing.** Mounting a CCD/MDS/NRG on Linux left a full-size BIN in the cache forever.
- **Tests on GitHub-hosted runners.** The new `test.yml` used `ubuntu-latest`; it now uses the station's own
  self-hosted runner like `release.yml`.

Still to verify on the real drive: tray menu after updating, one CHD made from a real disc, ProtectionScan and
par2 downloads, Q-subchannel on the GT50N.

