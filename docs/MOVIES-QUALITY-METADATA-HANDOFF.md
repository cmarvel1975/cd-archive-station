# Movies quality and metadata draft — Claude handoff

## Product mission and scope

CD Archive Station's product mission is universal optical-media preservation, not a DVD-only ripper. The project must preserve discs regardless of source, author, or authoring application: commercial movies, home-authored video, wedding/funeral/memorial and family keepsakes, photo slideshows, software/game discs, audio CDs, mixed-mode discs, and other optical media.

Read these documents first:
- [Universal Optical Media Preservation requirements](UNIVERSAL-OPTICAL-MEDIA-PRESERVATION.md)
- [Project roadmap](../ROADMAP.md)
- [DVD recovery reference analysis](DVD-RIPPER-REFERENCE-ANALYSIS.md)

Preserve the best available original representation before creating derivatives. Keep originals immutable. MP4/MKV, FLAC/WAV, repaired/patched images, extracted files, and installed copies are access/working derivatives, not replacements for preservation masters. Report read errors and substituted bytes honestly. Multi-disc packages must stay grouped and request/eject for the next disc before another package begins.

This requirements alignment is documentation and product direction. It does not mean audio CD, mixed-mode, VCD/SVCD, universal identification, IFO-aware DVD selection, or complete multi-disc orchestration are already implemented.

## Context of this draft

This draft extends the existing Movies page in CD Archive Station. The repository has a docs directory; this file records the implemented movie-workflow draft and follow-up work for the next engineering session.

## Implemented in this draft

- Read the Windows optical drive volume label using the Windows volume-information API during a scan. Fall back to the existing drive/folder label if Windows cannot provide one.
- Keep the frontend's existing title-prefill behavior, which now receives a meaningful DVD volume label instead of only a drive letter for labeled discs. The title remains editable.
- Keep Best (x264 CRF 16 / slow), High (CRF 18 / slow), Balanced (CRF 21 / medium), and Smaller (CRF 24 / medium) quality presets.
- Add Automatic encoding that prefers NVIDIA H.264 NVENC and falls back to CPU x264 if NVENC is unavailable or fails; explicit GPU and CPU modes are also available.
- Combine selected video segments into one continuous MP4 by default. Optional numbered MP4 parts are available at approximately 680 MB, 1 GB, 2 GB, or 4.3 GB.
- Preserve the original-disc-copy workflow. Original files are mandatory and are never deleted by a UI option.

## Important existing behavior

- DVD title sets are currently detected from VIDEO_TS/VTS_nn_[1-9].VOB segments.
- The UI currently checks the largest title set by total VOB bytes by default. This is only a heuristic, not a verified main-feature detector.
- The current FFmpeg pipeline combines selected title-set segments into one continuous MP4 by default and preserves the exact copied DVD files separately. Optional splitting creates numbered MP4 parts after encoding; keyframe-aligned cuts make part sizes approximate. If encoding fails after the original copy completes, the original is retained and the derived movie output is cleared for recovery. A new backup attempt still starts from the source, so the disc or source folder must remain available.
- Disc label metadata is not the same thing as a verified commercial movie title. The user can edit the prefilled title.
- The movie-copy read path may substitute zero bytes for persistently unreadable sectors; the next integrity-focused implementation should make every failed range and substitution explicit in a structured recovery manifest.

## Claude follow-up work

1. Implement the safe read-recovery manifest described in DVD-RIPPER-REFERENCE-ANALYSIS.md: expected size/hash, failed ranges/sectors, retries, substitution decisions, per-file bad-sector counts, and whole-archive integrity status.
2. Add deterministic tests for transient/persistent read failures, offsets, exact output size, manifest consistency, and cleanup of incomplete temporary files.
3. Improve DVD main-feature detection using IFO title/program-chain/chapter metadata and runtime evidence. Do not assume the largest VOB set is always the feature.
4. Expose detected runtime, frame size, frame rate, codecs, audio tracks, and subtitles in the scan preview.
5. Validate NVENC on the GTX 1080 Ti with the installed driver and FFmpeg build; compare playback and visual quality with CPU x264.
6. Validate size-based MP4 splitting on representative TVs/players and document keyframe-aligned size tolerances.
5. Review encoder stream mapping. The current code selects the first video stream, maps audio streams, and disables subtitle output. Design explicit user-selectable audio/subtitle preservation.
6. Verify multi-segment VOB handling, including seamless concatenation, audio continuity, chapter mapping, and playback.
7. Confirm whether RF 16 is an appropriate default after visual comparisons on representative home-video DVDs. Maintain source resolution; do not upscale by default.
8. Keep this work scoped: do not attempt the full universal-format adapter suite in the same task. Select one testable implementation slice, update the central documentation, test it, and prepare a precise handoff.

## Validation status

- GitHub source edits were made on a dedicated branch.
- No local Windows runtime, optical drive, FFmpeg encode, or repository test runner was available through this GitHub-only editing session.
- The latest known test workflow lookup did not establish a passing CI run. Do not claim runtime or CI verification without checking the current commit's actual run results.
- Do not treat this draft as runtime-verified or release-ready.
