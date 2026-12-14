# Universal Optical Media Preservation — Product Requirements

**Status:** Product direction and staged requirements. This document does not claim that every listed capability is implemented.

## 1. Mission

CD Archive Station preserves and makes accessible the contents of optical discs the user owns, regardless of disc type, source, author, or authoring application. Its purpose is broader than PC game imaging and broader than DVD movie conversion.

The system must preserve the best recoverable representation of the source first, then create separate usable access copies where appropriate. It must never silently discard content, overwrite the preservation master, or describe a damaged/substituted copy as clean.

## 2. Media in scope

- Commercial DVD movies, including rare and out-of-print titles.
- Home-authored DVDs and video discs created with free or commercial authoring software.
- Wedding, funeral, memorial, family-history, photo-slideshow, and other personal/irreplaceable discs.
- PC game and software CDs/DVDs, installers, drivers, utilities, bootable media, and custom data discs.
- Audio CDs and mixed-mode discs containing both audio and data tracks.
- CD-ROM, DVD-ROM, DVD-Video, VCD, SVCD, and unknown, hybrid, or multisession optical media.

The authoring software is not the classification. The physical/logical format, track/session layout, filesystem, and content determine the appropriate preservation path.

## 3. Non-negotiable preservation rules

1. **Read-only source:** Never write to the inserted source disc.
2. **Preserve before transform:** Capture the best available original representation before transcoding, repairing, patching, renaming, or reorganizing.
3. **Separate master and access copies:** An ISO/BIN-CUE/audio image or exact file-level copy is the preservation master. MP4/MKV, FLAC/WAV, extracted files, mounted installations, repaired images, and patched images are derivatives.
4. **No silent loss:** Record files, tracks, sessions, boot information, DVD structures, metadata, and any inaccessible elements that the format/drive exposes.
5. **Integrity honesty:** Record hashes, read attempts, failed ranges/sectors, retries, substitutions, and validation. If bytes are substituted or sectors remain unreadable, mark the result accordingly.
6. **Never overwrite:** Existing preservation masters are immutable. Re-runs create a new attempt/version or require explicit user action.
7. **Uncertainty is visible:** Ask the user when disc identity, package grouping, title selection, or recovery decisions are uncertain. Suggested names remain editable.
8. **Multi-disc continuity:** Keep all discs belonging to one product, movie set, or personal package together. Eject and request the next disc before beginning another package.
9. **Recover what is reasonably recoverable:** Retry and salvage readable content, retain partial results and diagnostics when safe, and clearly report what could not be recovered.
10. **Protection boundary:** Detect and report access restrictions where possible. Do not add unauthorized circumvention or decrypt protected commercial content. Do not modify a source image in place.

## 4. Preservation formats and access copies

| Media | Preservation master | Separate access copy |
|---|---|---|
| CD-ROM, DVD-ROM, software, games | Best available sector image (ISO or BIN/CUE as appropriate), plus file inventory | Browse, mount, install, or run in a compatible environment |
| DVD-Video | Full readable image or exact original VIDEO_TS structure, including IFO/BUP/VOB files | MP4/MKV retaining selected video, audio, chapters, and subtitles where available |
| Audio CD | Track-aware image such as BIN/CUE where supported; preserve track order and gaps | Lossless FLAC/WAV tracks and metadata |
| Mixed-mode CD | Track-aware BIN/CUE and separate data-track representation | Lossless audio tracks plus accessible data files |
| VCD / SVCD | Full readable image or exact original directory/file structure | Compatible MPEG video files |
| Home/personal video or slideshow | Original image or exact original files and directory structure | Convenient playable video/photo copies |
| Unknown / hybrid / multisession | Read-only image and detailed inspection report where possible | Only after the format and content are identified |

An ISO is not a universal representation. Audio CDs and mixed-mode discs require track-aware handling; a simple file copy may omit session layout, track gaps, subchannel information, or boot behavior. The application must state when the drive or selected format cannot expose a feature.

## 5. Universal identification

Before choosing a processing workflow, inspect and record what the drive can expose:

- Media classification and confidence: CD-ROM, DVD-ROM, DVD-Video, Audio CD, mixed-mode, VCD, SVCD, multisession, hybrid, or unknown.
- Disc and volume labels, filesystem(s), directory layout, boot indicators, sessions, tracks, track types, and sector sizes.
- Recognizable content signatures and metadata, without treating a filename or volume label as verified identity.
- Disc count/package clues, serials, volume numbering, and relationships to previously archived discs.
- Readability and drive capability limitations.

If identification is uncertain, retain a generic archive name and ask the user to confirm. Never force unknown media into the game or movie workflow.

## 6. Media-specific processing requirements

### DVD-Video and video discs
- Preserve the complete readable source structure before encoding.
- Parse IFO metadata for titles, chapters, program chains, durations, and stream relationships. Largest-VOB-size selection is only a weak fallback heuristic.
- Preview detected runtime, resolution, frame rate, video/audio codecs, language tracks, and subtitles.
- Let the user select the intended title and audio/subtitle streams.
- Preserve menus and navigation structures in the master; explain that a flat MP4/MKV access copy does not reproduce the original DVD menu experience.
- Handle multi-segment VOB titles without dropped frames, audio gaps, or broken continuity.
- Detect/report protection rather than bypassing it.

### Audio CDs
- Preserve track order, boundaries, pregaps/gaps, and disc layout to the extent supported by the drive and image format.
- Extract access tracks losslessly to FLAC/WAV.
- Record read offsets, retries, AccurateRip or other verification results where available, and metadata source/confidence.
- Never represent a collection of WAV files as a complete disc image.

### Data, software, and game discs
- Preserve filesystem layout, file metadata, boot sectors/catalogs, sessions, and tracks where possible.
- Keep installers, drivers, utilities, game data, readme/manual files, and autorun content.
- Support multi-disc installers as one package with explicit disc numbering.
- Keep repair, patching, mounting, and installation outputs separate from the master.

### Personal and authored discs
- Treat wedding, funeral, memorial, family, slideshow, and home-video discs as high-value preservation items.
- Preserve all accessible source files and their directory structure before producing convenient playback copies.
- Do not assume a commercial DVD layout; inspect content and authoring structure.
- Retain original menus, slides, photos, chapter files, and supplemental content where readable.

## 7. Read recovery and integrity reporting

For every capture attempt, record at minimum:

- Source disc identity, drive identity, media type, attempt ID, and timestamp.
- Expected and actual byte/sector counts for each output.
- File hashes after capture, and hashes of derivatives separately.
- Failed read offsets/sectors/ranges, retry counts, read outcomes, and whether bytes were recovered or substituted.
- Recovery method and source of any externally supplied replacement data.
- Per-file and whole-disc integrity status.
- Validation performed and validation not possible.

Required distinctions:

- VERIFIED: applicable checks passed with no unresolved read errors or substituted bytes; list the checks actually performed.
- COMPLETED_WITH_READ_ERRORS: a usable result exists but unreadable bytes were substituted or remain unrecovered.
- COMPLETED_WITH_ERRORS: output exists but validation failed or could not be completed.
- PARTIAL: capture stopped early; preserve partial output and diagnostics when safe.
- FAILED: no usable result was produced; retain diagnostics and recoverable partial data when safe.

A playable access copy does not prove that the original disc was completely preserved.

## 8. Multi-disc package workflow

1. User starts a new package or selects an existing one.
2. Application requests the first disc and identifies it.
3. Application suggests package/disc names from volume labels and content, with editable user confirmation.
4. Preserve and verify that disc; record its role and sequence.
5. Automatically eject and clearly request the next disc when the current disc is complete.
6. Repeat until the declared disc count is complete or the user marks a disc missing/unknown.
7. Do not move to a different package until the current package is complete or explicitly paused.
8. Keep package-level metadata, per-disc reports, and cross-disc relationships together.

## 9. Library and user experience

- Searchable library by title, package, disc label, media type, author/source where known, date, and integrity status.
- Clear distinction between preservation masters and access/derived copies.
- Playback or launch actions for supported derivatives without changing the master.
- Per-disc and package-level reports that explain what was preserved, converted, skipped, damaged, or unavailable.
- Resume/retry workflows that use retained archives when possible and do not unnecessarily require the source disc again.
- Clear warnings before actions that create large files, require optional drivers, or cannot preserve a feature.

## 10. Delivery sequence

The project should advance in small, testable slices. Do not attempt every media format in one implementation task.

1. **Requirements and truthful capability inventory:** align README, roadmap, and handoff material with this mission; distinguish implemented from planned behavior.
2. **Integrity foundation:** structured recovery manifests for existing copy workflows; explicit status propagation and tests.
3. **Universal identification model:** classify media, sessions, tracks, filesystems, and confidence before dispatching.
4. **Preservation adapters:** define and test separate image/file-level paths for data, audio, video, mixed-mode, and unknown media.
5. **DVD structure and access-copy quality:** IFO-aware title/chapter selection and explicit stream selection.
6. **Audio CD and mixed-mode:** track-aware imaging, gaps, lossless extraction, and verification.
7. **Multi-disc package orchestration:** naming, sequencing, auto-eject, next-disc prompt, pause/resume.
8. **Library and playback:** searchable package catalog, master/derivative relationships, and integrity-aware UI.
9. **Hardware and real-media validation:** test across supported drives and representative clean, damaged, authored, commercial, audio, and multisession discs.

Each slice must include tests, honest validation notes, documentation, and a handoff. Do not mark a capability supported until its preservation and verification path is implemented and tested.
