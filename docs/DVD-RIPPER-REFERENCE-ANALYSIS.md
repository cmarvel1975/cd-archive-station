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

## Current CD Archive Station gaps identified

- `src/movies.py::copy_file` currently copies in 1 MiB chunks; after a failed/short chunk read it retries individual 2048-byte sectors three times, fills still-unreadable sectors with zero bytes, and returns only an aggregate bad-sector count.
- There is no per-sector recovery sidecar or structured map in the movie archive.
- The current DVD scan groups `VTS_nn_[1-9].VOB` by title set; the default feature choice still uses aggregate VOB size, not IFO title/chapter metadata.
- The movie-copy recovery path should explicitly distinguish fully readable originals from originals containing substituted sectors before encoding or presenting the archive as verified.

## Proposed next implementation slice

Implement a safe read-recovery manifest for movie originals:

- Record each file's expected size and SHA-256 after copy.
- Record every failed read range / sector, retry count, and substitution decision in JSONL.
- Include per-file bad-sector counts and an overall integrity status in `movie.json`.
- Ensure logs identify the archive as `COMPLETED_WITH_READ_ERRORS` when any bytes were substituted; never label it clean.
- Add deterministic unit tests for transient read failures, persistent failures, exact output size, offsets, manifest consistency, and cleanup of incomplete temporary files.
- Keep this separate from main-feature detection and FFmpeg stream-selection work so each can be tested independently.

## Validation

Source review only. No Windows optical-drive tests, real damaged-disc recovery, or DVD playback/encode validation was performed as part of this research.
