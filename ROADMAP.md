# CD Archive Station — Roadmap

> Product direction: [Universal Optical Media Preservation](docs/UNIVERSAL-OPTICAL-MEDIA-PRESERVATION.md). This roadmap separates existing functionality from planned work. A media type is not considered supported until its preservation and verification path is implemented and tested.

## Mission

Preserve every reasonably recoverable optical disc the user owns, regardless of source or authoring software. Preserve the best available original representation first; create separate usable access copies second. Keep original masters immutable, group related multi-disc packages, and report every read/verification limitation honestly.

Scope includes commercial and home-authored DVD movies, home videos, wedding/funeral/memorial and family keepsakes, photo slideshows, PC games and software, installers/drivers/utilities, audio CDs, mixed-mode discs, VCD/SVCD, CD-ROM, DVD-ROM, and unknown/hybrid media.

## Existing project baseline

The repository already has Windows data-disc imaging/recovery and inventory functionality, plus a Movies workflow that preserves readable DVD source files and generates H.264/AAC access copies. Those are existing starting points, not proof that all optical formats are supported.

- Existing data-disc work includes raw/deep-read paths, redumper integration on supported drives, recovery/repair derivatives, hashes/reports, mounting, and game-oriented workflows.
- Existing Movies work includes DVD source-file copying and video encoding. Main-feature selection still uses a VOB-size heuristic rather than full IFO title/program-chain analysis.
- Existing movie-copy logic can substitute zero bytes for persistently unreadable sectors. v0.13.0 adds per-file JSONL records for failed ranges, retry outcomes, substitutions, and expected/actual sizes; equivalent structured coverage across every imaging/recovery engine remains outstanding.
- Audio CD, mixed-mode, VCD/SVCD, universal media classification, and complete package-level multi-disc orchestration are not yet established as fully supported capabilities.
- Do not advertise a feature as complete without implementation, automated tests, and representative real-media validation.

## Delivery phases

### Phase 1 — Preservation contract and capability inventory
- [x] Define the universal optical-media mission and preservation rules.
- [x] Document the difference between preservation masters and access/derived copies.
- [x] Identify media classes and their appropriate preservation representations.
- [ ] Audit every UI action and backend path against the preservation contract.
- [ ] Publish a tested capability matrix: supported, partial, unsupported, and hardware-dependent.
- [ ] Ensure no UI option can silently delete or overwrite a preservation master.

### Phase 2 — Integrity and damage-recovery foundation
- [ ] Add structured JSONL recovery records for each failed read range/sector, retry, and substitution decision.
- [ ] Record expected/actual size, SHA-256, per-file bad-sector counts, and whole-disc integrity status.
- [ ] Propagate COMPLETED_WITH_READ_ERRORS whenever bytes are substituted or unrecovered.
- [ ] Keep partial results and diagnostics when safe; never label a damaged copy VERIFIED.
- [ ] Add deterministic tests for transient and persistent read failures, offsets, output size, manifest consistency, and temporary-file cleanup.
- [ ] Ensure encode failure never deletes the preserved original; allow retry from the retained archive without requiring the disc again where feasible.

### Phase 3 — Universal disc identification
- [ ] Detect CD-ROM, DVD-ROM, DVD-Video, Audio CD, mixed-mode, VCD, SVCD, multisession, hybrid, and unknown media.
- [ ] Inspect track/session layout, sector sizes, filesystems, volume labels, boot indicators, and recognizable content.
- [ ] Record identification confidence and drive limitations.
- [ ] Route media to a format-appropriate workflow; never force unknown media into a game/movie path.
- [ ] Offer editable naming and confirmation when identity is uncertain.

### Phase 4 — Preservation adapters
- [ ] Define format-aware preservation interfaces and archive metadata.
- [ ] Preserve data discs as the best available ISO/BIN-CUE or exact file-level copy, including boot and filesystem information where accessible.
- [ ] Preserve audio discs with track-aware imaging, order, boundaries, and gaps where supported.
- [ ] Preserve mixed-mode discs with both audio and data tracks represented.
- [ ] Preserve DVD-Video structures (VIDEO_TS, IFO, BUP, VOB) and original menus/navigation where readable.
- [ ] Preserve VCD/SVCD and unknown media without assuming an ISO or DVD file layout is sufficient.
- [ ] Record every limitation imposed by the drive, disc condition, or chosen image format.

### Phase 5 — DVD/video access-copy quality
- [ ] Parse IFO metadata for title sets, program chains, chapters, durations, and stream relationships.
- [ ] Replace largest-VOB-only main-feature selection with evidence-based title selection and a clear user override.
- [ ] Preview runtime, resolution, frame rate, video/audio codecs, languages, and subtitles.
- [ ] Offer explicit audio and subtitle stream selection; preserve all selected streams in the derivative.
- [ ] Validate multi-segment VOB continuity, audio sync, chapter mapping, and output playback.
- [ ] Preserve original menus and navigation in the master; explain that MP4/MKV derivatives do not recreate DVD menus.
- [ ] Keep source resolution by default; avoid unintended upscaling or unnecessary quality loss.


### Phase 6 — Audio CD and mixed-mode
- [ ] Capture track-aware disc images such as BIN/CUE where supported.
- [ ] Preserve track order, pregaps/gaps, offsets, and layout metadata to the extent the drive exposes them.
- [ ] Extract lossless FLAC/WAV access tracks.
- [ ] Record metadata source/confidence and audio verification results where available.
- [ ] Test audio discs and mixed-mode discs on representative drives, including read-error cases.

### Phase 7 — Multi-disc package orchestration
- [ ] Start or resume a package and record expected disc count when known.
- [ ] Identify each disc and suggest package/disc names from labels and content; allow manual correction.
- [ ] Preserve and verify each disc before requesting the next.
- [ ] Automatically eject and prompt for the next disc in the same package.
- [ ] Prevent accidental transition to a new package while the current one is incomplete; allow pause or explicit missing-disc status.
- [ ] Keep package-level metadata, per-disc reports, and cross-disc relationships together.
- [ ] Add safe resume/retry using retained archives where possible.

### Phase 8 — Library, playback, and reporting
- [ ] Search/filter by title, package, disc label, media type, date, and integrity status.
- [ ] Visually distinguish preservation masters from access copies and repaired/patched derivatives.
- [ ] Add playback/launch actions for supported derivatives without modifying masters.
- [ ] Provide package-level and disc-level reports of preserved, converted, skipped, damaged, and unavailable content.
- [ ] Make integrity state and validation scope visible in the library.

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
| 0.6.0 | Existing work | Deep read (C2 + EDC/ECC repair), repair/patch, Mount & Play, logs |
| 1.0.0 | Future goal | Reliable universal optical-media preservation foundation, with an honest supported-format matrix |

## Existing deep-read / repair backlog

- [ ] Sub-channel (Q) capture into .sub where supported and lawful.
- [ ] Second-drive recovery: merge independent reads from multiple drives.
- [ ] Known official patch catalogue per game, with source and checksum.
- [ ] Drive health panel and speed history.
- [ ] Library cover/box photos and exportable inventory.
- [ ] Batch queue improvements after multi-disc package workflow is reliable.

## Release discipline

Every implementation slice must include focused tests, a full relevant regression run, documentation, and a handoff note. Hardware-dependent behavior must be validated on real supported drives before it is called verified. Do not combine unrelated phases into one oversized task.
