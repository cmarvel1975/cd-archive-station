# Claude Handoff — Movie Preservation and Guest Sharing

Repository: https://github.com/cmarvel1975/cd-archive-station
Working branch: `chatgpt/movie-metadata-quality-defaults`
Pull request: #13 — https://github.com/cmarvel1975/cd-archive-station/pull/13
Base: `main`
Current intent: finish this focused implementation slice, validate it, and keep PR #13 open and draft until reviewed. Do not merge without explicit owner approval.

## Product decisions

- The library owner/admin retains the full preservation archive and diagnostics.
- Guests should see finished titles and disc numbers, not raw directory listings or internal file names.
- Only completed/verified packages are eligible for sharing. A multi-disc package is not published while any included disc is incomplete.
- A guest request remains pending until the owner approves it. Approval lasts 48 hours.
- After approval, the guest gets one Download button for one named ZIP package. The archive preserves the original relative directory structure needed by the disc contents.
- Internal logs and recovery reports are excluded from guest archives.
- The guest download UI reads the response stream, displays transfer progress, and offers Cancel. Aborting the browser request closes the stream; the server catches the disconnected client and cleans up its temporary ZIP.
- The owner's original archive remains unchanged.

## Movie workflow already present on this branch

- Editable title prefilled from optical-drive volume label when available.
- Automatic encoder selection prefers NVIDIA NVENC and falls back to CPU x264; explicit GPU/CPU options exist.
- Best, High, Balanced, and Smaller quality presets.
- One continuous MP4 is the default; optional numbered size-based parts are available.
- Original disc files are retained even if encoding fails.
- Selected title-set/video segments are combined into one MP4. Main-feature selection is still a VOB-size heuristic, not full IFO-aware title detection.

## Changes made in this continuation

- `src/share.py`: approved requests no longer return individual file names to the guest UI. The API returns readiness and aggregate size only.
- `src/share.py`: approved request download is now one ZIP endpoint instead of per-file download links.
- `src/share.py`: excludes log files, hash-list files, and named read-recovery reports from guest ZIPs.
- `src/share.py`: guest request list shows title/disc/status and one Download button. Transfer progress is shown and Cancel aborts the request. An interrupted transfer is logged.
- `src/share.py`: recipient-facing copy labels are human-readable rather than internal directory names.

## Artwork / box covers

Box art and movie covers are not yet implemented as a complete feature. The intended next slice is a local artwork field per package/movie, with owner-only add/replace/remove controls and a thumbnail in the library. Store artwork inside the library (not mixed into preservation masters), preserve the original image, and support common JPG/PNG/WebP formats. Online metadata lookup should be optional and require owner confirmation; never silently attach a wrong cover based only on a fuzzy title match.

## Validation required before calling this complete

1. Run the Python unit test suite, including `tests/test_movie_original_retention.py`.
2. Add focused share tests for: incomplete package hidden; complete package visible; stale invite cannot request an item after it becomes incomplete; approved guest response contains no file names; ZIP retains required relative paths; diagnostics are excluded; expired/denied requests cannot download.
3. Test download cancellation during transfer and confirm temporary ZIP cleanup.
4. Exercise guest UI in a browser: pending -> approved -> download -> progress -> cancel -> retry -> complete.
5. Validate movie MP4 playback, NVENC and CPU fallback, and split behavior on the target Windows machine.
6. Review security of archive traversal, symlinks, file mutation during ZIP creation, and temporary-file cleanup.
7. Verify that package-level publication semantics match actual multi-disc workflow and that movie outputs are only exposed after every MP4 listed in metadata exists and is non-empty.

## Important current limitations

- No tests have been executed for the latest guest-sharing changes in this GitHub-only session.
- Browser download cancellation aborts the HTTP stream; the ZIP is built before streaming starts, so cancellation during the ZIP preparation phase may not stop archive creation immediately. Ensure cleanup still occurs.
- The current guest ZIP contains the selected approved copy's files except excluded diagnostics. It is not yet a curated installer-only package. Keep the original image private by default in a future sharing policy if a verified install-ready files copy is available.
- Artwork/cover support remains planned, not implemented.
- No real optical drive, GPU, or playback validation was performed here.

## Recent commits

- `bf29563043218c5922320a2dabb6769cf964de7c` — Add single-file approved downloads with transfer cancellation.
- `75e68997a2e4910b011dd6e90b6ed733e38c9672` — Use recipient-friendly names for shared deliverables.

Fetch the latest branch head before editing; additional commits may have landed after this note.
