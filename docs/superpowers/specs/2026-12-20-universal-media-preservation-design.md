# Universal optical-media preservation upgrade — design

## Intent
CD Archive Station exists to rescue aging and scratched optical media before reflective-layer loss, corrosion, scratches, or drive failure make the contents unreadable. Preserve the best available source representation first; create playback and convenience derivatives only after the preservation master is safe.

## Goals
- Improve recovery decisions and keep read failures visible and auditable.
- Support common optical image formats without silently flattening track-aware images.
- Make mounting and inspection consistent across Windows and Linux.
- Treat data CD/DVD, audio CD, mixed-mode, DVD-Video, VCD/SVCD, and unknown media as different workflows.
- Reuse mature external tools where appropriate, while respecting each project's license and retaining provenance.
- Add repeatable tests and release a downloadable Windows installer plus Linux packages.

## Non-goals
- Claim every optical format or every damaged disc is recoverable.
- Replace specialized hardware requirements with software claims.
- Rewrite GPL projects into the MIT application.
- Modify source discs or overwrite preservation masters.
- Treat a playable MP4 or mounted image as proof of a complete bit-exact dump.

## Preservation contract
1. Source media is read-only.
2. The first artifact is a preservation master: ISO for suitable data discs; BIN/CUE or another track-aware format for audio/mixed-mode; complete VIDEO_TS or full image for DVD-Video; native source representation for formats that cannot be faithfully represented as ISO.
3. Access copies (MP4/MKV, FLAC/WAV, extracted files, mounted copies) are derivatives.
4. Record hashes, image format, track/session map, read errors, retries, substitutions, and validation scope.
5. Use statuses VERIFIED, COMPLETED_WITH_READ_ERRORS, COMPLETED_WITH_ERRORS, PARTIAL, and FAILED honestly.
6. Never overwrite a prior master. Recovery and repair write to new derivative paths.
7. Never infer recoverability from successful playback.

## Approaches considered
1. Port code from specialist projects into the application. Rejected: key dumpers and rippers use GPL-family licenses; copying their implementation into the MIT app creates avoidable licensing and maintenance risk.
2. Bundle multiple engines and let the app orchestrate them. Useful only where there is a clear platform and hardware fit; raises installer size, update, and dependency complexity.
3. Use a format-aware adapter architecture: keep CD Archive Station's own read-only orchestration and verification, call mature external tools as separate processes when supported, and use documented algorithms/specifications for small internal functions. Selected because it preserves the existing Python/PowerShell architecture, keeps licenses isolated, and lets the UI explain hardware limitations.

## Research findings
- redumper: strongest raw optical dumping path for supported drives; incremental refinement, C2/SCSI recovery, raw subchannel, audio offset, and CD/DVD/BD. GPL-3. Use as a separate executable; don't copy code.
- DiscImageCreator: broad Windows-oriented dumping and device support; GPL-family. Treat as an optional engine candidate, not a mandatory dependency.
- Aaru: broad media preservation, image identification, conversion, and verification. GPLv2 core with component-specific licensing; use as an external tool only after per-component/license and release compatibility review.
- MPF: useful workflow/UI reference for orchestrating redumper, Aaru, and DiscImageCreator; review UX and output parsing, do not copy C# code without checking its license.
- whipper / cyanrip / CUETools: secure audio CD extraction, AccurateRip/CTDB, offsets, pregaps, metadata, CUE preservation. Current app already implements AccurateRip/CTDB lookups; prioritize gap/subchannel completeness rather than duplicating checksum code.
- dvdisaster: image-level Reed-Solomon ECC for pre-protected images; cannot recreate ECC for sectors already lost before protection was created. Use only on copies and clearly label its requirements.
- GNU ddrescue: mapfile-based staged recovery, good areas first then trimming/scraping/retries and reverse reads. Useful for block-readable data media on supported OSes; it is not a secure Audio-CD ripper.
- libarchive: ISO9660 and common archive reader; useful for browsing/extraction, not a raw-disc acquisition engine.
- WinCDEmu: ISO, CUE, NRG, MDS/MDF, CCD, IMG mounting on Windows; preserve CUE/CCD/MDS descriptors and companion files.
- Windows IMAPI2: mastering/burning support for ISO9660/Joliet/UDF, not a raw clone engine; Windows mounting is a separate capability.
- NIST/Canadian Conservation Institute guidance: label-side reflective-layer damage is especially serious; fingerprints/smudges can be worse than fine radial scratches; different drives can recover different marginal sectors. Prioritize immediate verified reads, clean handling, and independent copies.

## Implementation scope for this release
- Audit and document the supported image-format path end to end.
- Fix image selection and Mount & Play so supported native image descriptors are not ignored; preserve companion files and use read-only mounting.
- Add regression tests for format selection, descriptor preference, and safe fallback behavior.
- Add a capability matrix and research/source/license register.
- Correct stale README version badge and make claims match tested capability.
- Keep existing recovery and imaging engines intact unless tests demonstrate a specific regression or gap.

## Acceptance criteria
- Tests cover all supported image types and descriptor precedence.
- A missing companion file or unsupported image produces a clear error, not an unsafe guessed mount.
- Mounting never writes to the source image; default mounts are read-only where the platform supports it.
- Existing tests remain green.
- Release workflow succeeds and v0.12.0 has MSI, fallback installer, DEB, and RPM assets where the runner supports them.
- Windows physical-drive smoke tests are recorded separately; CI cannot substitute for those tests.

## Implementation calls
- Use current Python/PowerShell architecture and existing installer build.
- Use existing imageconv normalization for formats not natively mountable on the current OS.
- Do not add a large new runtime dependency until a concrete unsupported media workflow requires it.