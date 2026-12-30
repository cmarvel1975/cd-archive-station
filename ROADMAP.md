# CD Archive Station — Roadmap

> Product direction: [Universal Optical Media Preservation](docs/UNIVERSAL-OPTICAL-MEDIA-PRESERVATION.md). This roadmap separates existing functionality from planned work. A media type is not considered supported until its preservation and verification path is implemented and tested.

## Mission

Preserve every reasonably recoverable optical disc the user owns, regardless of source or authoring software. Preserve the best available original representation first; create separate usable access copies second. Keep original masters immutable, group related multi-disc packages, and report every read/verification limitation honestly.

Scope includes commercial and home-authored DVD movies, home videos, wedding/funeral/memorial and family keepsakes, photo slideshows, PC games and software, installers/drivers/utilities, audio CDs, mixed-mode discs, VCD/SVCD, CD-ROM, DVD-ROM, and unknown/hybrid media.

## Status at 0.16.0 (2026-12-21)

What the app does today, and how far each part has been proven. "Real media" means checked on a real disc in a real drive (DigiDesktop's LG GT50N unless noted); "tests" means automated tests only.

| Area | State | Proof |
|---|---|---|
| Data CD-ROM imaging (raw BIN/CUE or ISO, C2 + EDC/ECC deep read, redumper on supported drives, standard reads) | Supported | Tests + real media (many game discs) |
| Damaged data discs (damage skip, re-read by disc turn, run-out sectors, per-file damage list) | Supported | Tests + real media (Games Disk v1/v2, Dungeon Siege, Icewind Dale, Soldier of Fortune, Vampire) |
| Repair of damaged files from proven online/local copies (fixed copy, original kept) | Supported, results depend on a matching copy existing online | Tests + live Internet Archive and soggi.org lookups |
| Identification against redump.org, AccurateRip and the CUETools database | Supported | Tests + real media |
| Music tracks on CD (track-aware BIN/CUE, offset, Q subchannel, MusicBrainz names, FLAC copies proven lossless) | Supported | Tests + real media (mixed-mode game discs); FLAC export tests only |
| Disc signatures (SafeDisc, LaserLock patterns recorded without altering the read stream) | Supported for recording | Real media (Mafia, SafeDisc 2.70) |
| Multi-disc sets (guided "disc N of M", eject, set state) | Supported | Tests + real media |
| DVD-Video access copies (AV1 / HEVC / H.264 from validated VOBs; main feature and chapters from IFO) | Supported for standard filesystem-readable discs and supported UDF layouts with optional user-supplied runtime | Tests + authored DVD and physical UDF/VOB validation |
| VCD / SVCD access copies | Partial | Tests only |
| Patches per game (PCGamingWiki, soggi.org, Internet Archive; virus check; install on Windows or in Wine) | Supported | Tests + live lookups |
| Import of downloaded images (CUE/BIN, ISO, CCD, MDS, NRG, ECM, CHD, archives) | Supported (not CDI/MDX/B5T) | Tests |
| Linux (Ubuntu 24.04/26.04, Debian 13, Fedora 45: .deb/.rpm, Wine runner, CDEmu) | Supported | Package tests in fresh containers + Fedora PC install |
| Library sharing (friends, search, segmented resumable downloads, direct station-to-station) | Supported | Tests |
| Audio CD as its own media type (pregap/hidden-track handling, FLAC set, per-track AccurateRip result in the UI) | Not yet | — |
| Blu-ray, DVD-Audio, multisession CD-Extra beyond the first session | Not supported | — |

## Delivery phases

### Phase 1 — Preservation contract and capability inventory
- [x] Define the universal optical-media mission and preservation rules.
- [x] Document the difference between preservation masters and access/derived copies.
- [x] Identify media classes and their appropriate preservation representations.
- [ ] Audit every UI action and backend path against the preservation contract.
- [x] Publish a tested capability matrix: supported, partial, unsupported, and hardware-dependent.
- [x] Ensure no UI option can silently delete or overwrite a preservation master. Audited 2026-12-22 (0.16.8):
  reading a disc that is already saved is refused ("Nothing was overwritten"); importing an image refuses an
  existing disc before copying; moving or renaming refuses a disc number or game that is taken and never overwrites
  a side folder; a friend's download refuses a disc copy that is already saved; deleting needs the owner's click
  and a confirmation that says it can't be undone. Every other delete in the code removes the app's own temporary
  work folders. Each refusal has a test (`test_preservation_guards.py`, `test_library_move.py`,
  `test_import_formats.py`, `test_identify_suggest.py`).

### Phase 2 — Integrity and damage-recovery foundation
- [x] Add structured JSONL recovery records for each failed read range/sector, retry, and substitution decision.
- [x] Record expected/actual size, SHA-256, per-file bad-sector counts, and whole-disc integrity status. (0.28.0: `recovery-manifest.json`, checked by the library health check.)
- [x] Propagate COMPLETED_WITH_READ_ERRORS whenever bytes are substituted or unrecovered.
- [x] Keep partial results and diagnostics when safe; never label a damaged copy VERIFIED.
- [x] Add deterministic tests for transient and persistent read failures, offsets, output size, manifest consistency, and temporary-file cleanup. (test_movie_bad_areas, test_movie_honest_copy, test_readrecord.)
- [x] Ensure encode failure never deletes the preserved original; allow retry from the retained archive without requiring the disc again where feasible. (0.16.17: Movies "Not finished" box with "Make the movie again"; a new read never replaces a waiting original.)

### Phase 3 — Universal disc identification
- [ ] Detect CD-ROM, DVD-ROM, DVD-Video, Audio CD, mixed-mode, VCD, SVCD, multisession, hybrid, and unknown media.
- [ ] Inspect track/session layout, sector sizes, filesystems, volume labels, boot indicators, and recognizable content.
- [ ] Record identification confidence and drive limitations.
- [ ] Route media to a format-appropriate workflow; never force unknown media into a game/movie path. (Partly: since 0.21.3 the Disc Reader refuses a movie DVD and points to the Movie Library.)
- [ ] Offer editable naming and confirmation when identity is uncertain.

### Phase 4 — Preservation adapters
- [ ] Define format-aware preservation interfaces and archive metadata.
- [ ] Preserve data discs as the best available ISO/BIN-CUE or exact file-level copy, including boot and filesystem information where accessible.
- [ ] Preserve audio discs with track-aware imaging, order, boundaries, and gaps where supported.
- [ ] Preserve mixed-mode discs with both audio and data tracks represented.
- [x] Preserve DVD-Video structures (VIDEO_TS, IFO, BUP, VOB) and original menus/navigation where readable. (Movie Library keeps the disc's files exactly as read in `Disc_NN/original/`, menus included; supported UDF layouts can use the optional VOB access path; `movies.py`.)
- [ ] Preserve VCD/SVCD and unknown media without assuming an ISO or DVD file layout is sufficient.
- [ ] Record every limitation imposed by the drive, disc condition, or chosen image format.

### Phase 5 — DVD/video access-copy quality
- [x] Parse IFO metadata for title sets, program chains, chapters, durations, and stream relationships.
- [x] Replace largest-VOB-only main-feature selection with evidence-based title selection and a clear user override.
- [ ] Preview runtime, resolution, frame rate, video/audio codecs, languages, and subtitles. (Partly: `dvdifo.py` reads each title's runtime, chapters, audio and subtitle streams from the IFO files; resolution/frame rate/codec preview not yet.)
- [ ] Offer explicit audio and subtitle stream selection; preserve all selected streams in the derivative.
- [ ] Validate multi-segment VOB continuity, audio sync, chapter mapping, and output playback.
- [ ] Preserve original menus and navigation in the master; explain that MP4/MKV derivatives do not recreate DVD menus.
- [ ] Keep source resolution by default; avoid unintended upscaling or unnecessary quality loss.


### Phase 6 — Audio CD and mixed-mode
- [x] Capture track-aware disc images such as BIN/CUE where supported.
- [x] Preserve track order, pregaps/gaps, offsets, and layout metadata to the extent the drive exposes them. (Pre-gaps from the Q sub-channel in `subq.py`, read offset from AccurateRip/CTDB in `audioverify.py`, track layout in the CUE.)
- [x] Extract lossless FLAC/WAV access tracks.
- [x] Record metadata source/confidence and audio verification results where available. (AccurateRip and CTDB results per track with their source; MusicBrainz lookups; `audioverify.py`, `musicbrainz.py`.)
- [ ] Test audio discs and mixed-mode discs on representative drives, including read-error cases.

### Phase 7 — Multi-disc package orchestration
- [x] Start or resume a package and record expected disc count when known.
- [x] Identify each disc and suggest package/disc names from labels and content; allow manual correction. (Identify suggests the title from discs read before, the redump.org size match, the disc's own programs and documents, and the label last, with "Check the title" when only the label is known; disc 2 joins disc 1's folder; both fields can be edited.)
- [x] Preserve and verify each disc before requesting the next. (Disc sets: each disc is read and checked, then ejected, before the next is asked for; a wrong disc is refused.)
- [x] Automatically eject and prompt for the next disc in the same package.
- [x] Prevent accidental transition to a new package while the current one is incomplete; allow pause or explicit missing-disc status. (Disc sets: Stop to pause and carry on later, "Skip disc N" closes the game without it and the Library and Export list show it as not saved.)
- [ ] Keep package-level metadata, per-disc reports, and cross-disc relationships together.
- [x] Add safe resume/retry using retained archives where possible. (Games: repair, patches and file checks run on the saved image without the disc; movies: "Make the movie again" from the saved original, 0.16.17.)

### Phase 8 — Library, playback, and reporting
- [x] Search/filter by title, package, disc label, media type, date, and integrity status. (0.16.11: one search box matches all of these; every word must match.)
- [x] Visually distinguish preservation masters from access copies and repaired/patched derivatives. (Library chips per game and disc: original = exactly as read, fixed = repaired from a proven outside source, patched, files; each its own colour with a tooltip. FLAC music and movie MP4s are listed apart from the image.)
- [x] Add playback/launch actions for supported derivatives without modifying masters. (Play / mount from the Library; DVD titles play from the image; archived copies are never changed by playing.)
- [x] Provide package-level and disc-level reports of preserved, converted, skipped, damaged, and unavailable content. (0.16.13 Library "Export list": per-game and per-disc report + CSV; 0.16.14 adds each disc's copies (repaired, patched, files taken out, music as FLAC) and a row for every disc of a set that was never saved.)
- [x] Make integrity state and validation scope visible in the library. (Badges say Verified (whole image matches redump.org) vs Files verified (every file checked, no reference image) vs saved with errors / repaired; Check library health re-hashes every saved file; music check result shown per disc.)

### Phase 9 — Hardware and real-media validation
- [ ] Build a drive capability matrix and document supported Windows/drive combinations.
- [ ] Test representative clean, scratched, authored, commercial, audio, mixed-mode, multisession, and multi-disc media.
- [ ] Verify image mounting, playback, track continuity, bootability, and hashes as applicable.
- [ ] Record known limitations and recovery outcomes; do not claim universal compatibility from unit tests alone.

## Historical release baseline

| Version | Status | Theme |
|---|---|---|
| 0.1.0 | Shipped | CLI imaging + inventory |
| 0.2.0 | Shipped | Dark GUI, redump.org matching, audio offset |
| 0.3.0 | Shipped | Output choice (ISO / BIN+CUE / ZIP), preflight, deep recovery, hash manifests, mount test |
| 0.4.x | Shipped | Standard-read imager, file salvage, installer |
| 0.5.x | Shipped | Modern UI, GitHub Releases, in-app updater |
| 0.6.0 | Shipped | Deep read (C2 + EDC/ECC repair), repair/patch, Mount & Play, logs |
| 0.7.x-0.8.x | Shipped | SafeDisc reads, recovery rounds, Linux .deb/.rpm, Wine runner, library sharing, image import |
| 0.9.x-0.13.x | Shipped | AccurateRip/CTDB proof, disc sets, MusicBrainz, CHD, drive report, recovery JSONL |
| 0.14.0-0.16.0 | Shipped | Run-out sectors, automatic repair, patches per game, AV1 movies, DVD titles and chapters |
| 1.0.0 | Future goal | Reliable universal optical-media preservation foundation, with an honest supported-format matrix |

## Existing deep-read / repair backlog

- [ ] Sub-channel (Q) capture into .sub where supported and lawful.
- [ ] Second-drive recovery: merge independent reads from multiple drives. (Partly: file-level salvage re-reads only the missing ranges, also on another drive, `salvage.py`; sector-level merge of two images not yet.)
- [x] Known official patch catalogue per game, with source and checksum.
- [x] Drive health panel and speed history. (Drive report card in Settings: redump tier, C2, offset, USB power; 0.16.15 adds the read speed history from every saved deep read.)
- [x] Library cover/box photos and exportable inventory. (Cover art per game in artwork/; Library "Export list" since 0.16.13.)
- [ ] Batch queue improvements after multi-disc package workflow is reliable.

## Release discipline

Every implementation slice must include focused tests, a full relevant regression run, documentation, and a handoff note. Hardware-dependent behavior must be validated on real supported drives before it is called verified. Do not combine unrelated phases into one oversized task.
