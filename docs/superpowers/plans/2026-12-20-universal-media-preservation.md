# Implementation plan — Universal media preservation v0.12.0

## Files to inspect and likely touch
- src/mountplay.py: archive image selection, mount target choice, read-only behavior.
- src/imageconv.py: existing native format parser and canonical conversion boundary; avoid rewriting parsers.
- src/importer.py: import metadata and format description.
- tests/test_imageconv.py, tests/test_import_formats.py, tests/test_linux_mount.py, and new tests/test_mount_image_formats.py.
- README.md, ROADMAP.md, THIRD_PARTY_NOTICES.md, docs/CD-CLONING-RESEARCH-2026-12.md.
- VERSION, version constants, changelog, release notes.

## Tasks
1. Baseline audit: enumerate all image types parsed by imageconv, all formats accepted by WinCDEmu, and current mount selection. Add a test matrix before behavior changes.
2. Implement a single helper that resolves an archive's preferred mountable image and its companion descriptor set. Prefer CUE for track-aware media; otherwise prefer native descriptor formats (CCD, MDS, NRG) before raw payloads; never choose MDF without MDS or BIN without its CUE/CCD when one is present.
3. Make Windows mounting pass supported native image types to WinCDEmu; use Windows Mount-DiskImage only for ISO/IMG types it natively supports. Keep Linux data-only mounts read-only and convert unsupported track-aware layouts through imageconv's validated path rather than treating arbitrary files as 2048-byte ISO.
4. Add regression tests for CUE/BIN, CCD/IMG/SUB, MDS/MDF, NRG, ISO, CHD, ECM, missing companion files, and descriptor preference. Add mocked platform mount tests; no real device required.
5. Add capability matrix (acquisition, import, inspect, mount, access-copy, validation) for CD-ROM, DVD-ROM, DVD-Video, Audio CD, mixed-mode, VCD/SVCD, CHD, BIN/CUE, CCD, MDS/MDF, NRG, ISO/UDF, and unknown/hybrid media. Mark partial/drive-dependent honestly.
6. Expand research document with repository survey, license classification, and code-reuse decisions. Update third-party notices only for tools actually integrated.
7. Update README badge and feature descriptions to match verified functionality; update roadmap to distinguish complete/partial/planned.
8. Run focused tests, full test suite, Python compile, package build, release workflow. Fix failures before PR.
9. Request independent review of diff and test evidence; merge only after critical/high findings are addressed.
10. Bump version to 0.12.0 and publish the release with available installer assets. Verify release API and asset names before reporting.

## Test-first rules
- Write tests for image selection and platform routing first.
- Run those tests and capture the expected failure before changing production code.
- Implement the smallest change that passes.
- Run focused tests after each task, then the complete suite.
- No release claim without current successful workflow and published assets.

## Out of scope for 0.12.0
- Raw subchannel/Q-channel capture on all drives.
- Multi-drive sector/sample merge.
- Full IFO/PGC-based DVD main-feature selection.
- Broad support for encrypted/proprietary formats or hardware-specific game discs.
- Claiming that damaged reflective layers can be reconstructed when no readable redundant data exists.