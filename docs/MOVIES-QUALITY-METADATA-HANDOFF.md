# Movies quality and metadata draft — Claude handoff

## Context
This draft extends the existing Movies page in CD Archive Station. The repository has no `docs/` directory at this revision; this file records the intended follow-up work for Claude.

## Implemented in this draft
- Read the Windows optical drive volume label using the Windows volume-information API during a scan. Fall back to the existing drive/folder label if Windows cannot provide one.
- Keep the frontend's existing title-prefill behavior, which now receives a meaningful DVD volume label instead of only a drive letter for labeled discs. The title remains editable.
- Add a `Best quality` encoding preset (x264 CRF 16, slow preset) and make it the UI and backend default.
- Keep High (CRF 18 / slow), Balanced (CRF 21 / medium), and Smaller (CRF 24 / medium) options.
- Preserve the original-disc-copy workflow and CSS detection. Original files are mandatory and are never deleted by a UI option. This draft does not bypass commercial DVD copy protection.

## Important existing behavior
- DVD title sets are currently detected from `VIDEO_TS/VTS_nn_[1-9].VOB` segments.
- The UI currently checks the largest title set by total VOB bytes by default. This is only a heuristic, not a verified main-feature detector.
- The current FFmpeg pipeline encodes one output per selected title set and preserves the exact copied DVD files separately. If encoding fails after the original copy completes, the original is retained and the derived movie output is cleared for recovery. A new backup attempt still starts from the source, so the disc or source folder must remain available.
- Disc label metadata is not the same thing as a verified commercial movie title. The user can edit the prefilled title.

## Claude follow-up work
1. Add focused unit tests for Windows volume-label lookup, fallback behavior, quality preset selection, and backend validation. Retention tests now cover mandatory originals and encode-failure recovery.
2. Improve main-feature detection using FFprobe duration, chapter count, and title-set metadata. Do not assume the largest VOB set is always the feature.
3. Expose detected runtime, frame size, frame rate, codecs, audio tracks, and subtitles in the scan preview.
4. Review the encoder's stream mapping. Current code selects the first video stream, maps all audio streams, and currently disables subtitle output. Design explicit user-selectable audio/subtitle preservation.
5. Confirm whether RF 16 is the right default after visual comparisons on representative home-video DVDs. Maintain source resolution; do not upscale by default.
6. Verify encoding behavior on multi-segment VOB title sets, including seamless segment concatenation and audio continuity.
7. Add tests to the project's existing test structure if present; run the full regression suite on the supported Windows/self-hosted environment.

## Validation status
- GitHub source edits were made on a dedicated branch.
- No local Windows runtime, optical drive, FFmpeg encode, or repository test runner was available through this GitHub-only editing session.
- Do not treat this draft as runtime-verified or release-ready.
