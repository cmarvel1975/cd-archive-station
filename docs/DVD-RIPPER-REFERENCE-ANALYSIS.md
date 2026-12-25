# DVD Read Recovery and Archive Integrity Notes

## Purpose

These notes capture DVD-specific lessons relevant to reliable optical-media preservation. They focus on read-only source handling, sector-aware recovery, archive integrity, and DVD-Video structure. They do not claim that the current application implements every recommendation below.

## Preservation workflow

Keep these operations separate so each can be tested and reported independently:

1. Physical-disc reading.
2. Sector/image recovery.
3. Filesystem and DVD-Video structure inspection.
4. Title, chapter, and stream selection.
5. Access-copy encoding.
6. Integrity verification and reporting.

Treat the source disc and preservation master as immutable. Perform extraction, repair, and encoding against retained working copies.

## Sector-aware recovery

A DVD should not be treated as one undifferentiated video file. Recovery diagnostics should identify the source file, byte offset or sector range, retry count, read outcome, and whether data was recovered or substituted.

Do not silently interpret an image with unreadable sectors as a clean copy. A damaged or partial result must be marked clearly and excluded from a clean-archive claim.

## DVD-Video structure

Parse DVD-Video IFO metadata for title, chapter, program-chain, duration, and stream relationships when selecting the main feature. VOB byte size alone is not sufficient evidence that a title set is the main feature.

Preserve the original VIDEO_TS structure and its readable IFO, BUP, and VOB files. Keep menus and navigation in the preservation master. A flat MP4/MKV access copy does not reproduce the original DVD navigation experience.

## Gaps identified, and where they stand (0.28.0)

- Per-sector recovery record: **closed.** `recovery.jsonl` logs every failed read, retry and substitution (0.12 on); `recovery-manifest.json` lists every unreadable range per file (0.28.0).
- Main feature chosen from IFO title and chapter data instead of VOB size: **closed** (`src/dvdifo.py`, 0.16.0).
- Fully read originals told apart from ones with substituted sectors: **closed.** `integrity_status` in `movie.json`, warnings on the Movies page, and a separate section in LIBRARY_HEALTH.md (0.28.0).
- Still open: a real scratched DVD on a real drive has not been used to prove this. The tests use simulated read errors.
- Not implemented, on purpose: an optional libdvdcss runtime plugin. See the handoff, "Outstanding requirement".

## The slice that was proposed here

Implemented in 0.28.0: size and SHA-256 per file after the copy, JSONL records, per-file bad-sector counts, an overall status in `movie.json`, `COMPLETED_WITH_READ_ERRORS` whenever bytes were substituted, and deterministic tests (`test_movie_bad_areas`, `test_movie_honest_copy`, `test_readrecord`).

## Validation

Source review only. No Windows optical-drive tests, real damaged-disc recovery, or DVD playback/encode validation was performed as part of this research.
