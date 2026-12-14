# DVD ripping and damaged-disc recovery research

## Reference reviewed
- Repository: https://github.com/sjpotter/dvdripper
- Default branch: `master`
- Project description: extract CSS from a DVD.
- Reviewed `README.md`, `DVDRipper.cpp`, `DVDRipper.h`, and `main.cpp`.
- The reference is a 2012 C++ implementation built around libcdio/libdvdcss and POSIX-style file/device operations.

## What the reference actually does
The project assumes an ISO image. It opens the image as an ISO9660 filesystem, locates files under `/video_ts/`, maps VOB file extents to logical sector ranges, and uses libdvdcss calls to locate keys and decrypt sectors in place. The write path opens the image read/write and modifies it. It is not a Windows-ready drop-in library or a general DVD title/main-feature detector.

## Safe lessons for CD Archive Station
1. Keep physical-disc reading, image recovery, filesystem extraction, title selection, and video encoding as separate stages.
2. Use sector/extent-aware diagnostics rather than treating a DVD as an undifferentiated video file.
3. Preserve a persistent recovery record for each read attempt: source file, offset/sector, retry count, read outcome, and whether data was recovered or substituted.
4. Do not silently interpret an image with unreadable sectors as a clean copy. A damaged/partial result must be marked clearly and excluded from a clean-archive claim.
5. Parse DVD-Video structure (IFO title/chapter/program-chain metadata) when choosing the main feature. VOB byte size alone is not sufficient.
6. Keep the source disc/image immutable. Perform extraction and encoding from a retained working copy.

## Explicit non-adoption
Do not port the reference's CSS decryption or in-place ISO modification into CD Archive Station. The current movie workflow intentionally detects CSS and stops; preserve that boundary. The reference README explains that it decrypts scrambled sectors in place, which is materially different from a read-only archive operation.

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
Source comparison only. No Windows optical-drive tests, real scratched-disc recovery, or DVD playback/encode validation was performed as part of this research.
