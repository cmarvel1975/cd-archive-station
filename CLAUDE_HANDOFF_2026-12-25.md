# Claude handoff: CD Archive Station, DVD movie preservation

Date: 2026-12-25. Repository: `cmarvel1975/cd-archive-station`. Branch: `claude/movie-read-records`, from main `f6f6764` (0.27.2).
This replaces the first handoff of the same name, which described uncommitted work on 0.12.0.

## State

Version 0.28.0 is merged (`fc9eb8a`, approved by the owner), released on 2026-12-25 and installed on DigiDesktop through the app's own
update: version 0.28.0, one window, still activated. The Fedora PC was not updated in this work.

## What was inspected

- The first handoff and every line of its uncommitted changes. They were made on `73ad37f` (0.12.0), 33 commits behind main.
- On main: `movies.py`, `fixity.py`, `recovery.py`, `vault.py`, `cdarchive.py` (health), `station_ui.py`, the page, the packaging
  lists and their tests.
- The owner's real library, read only and by file size only: 44 disc folders, 191 files unchanged, 0 missing. As read: 22 proven, 13 with
  parts not read or not proven, 9 with nothing recorded. It holds no movies yet.

## What happened to the first session's changes

| Change | Outcome | Why |
|---|---|---|
| CSS refusal removed | Not taken; the refusal stays | It does not make encrypted sectors readable; it only led to a copy full of failed reads |
| Per-file read errors, `recovery-manifest.json` | Rebuilt on today's code | main had a step log but no per-file ranges |
| Fixity kept apart from "was the disc read completely" | Rebuilt | The first version hid damage warnings when a copy was also incomplete |
| Report turned into ASCII | Replaced | It destroyed real titles. The report is now UTF-8 with a byte order mark |
| Settings in two columns | Not needed | main already has a newer responsive layout; checked at 1440, 1000 and 390 px |

The original changes are not lost: see "Owner's local clone".

## What changed

- `src/readrecord.py` (new): writes, checks and reads `recovery-manifest.json`. A missing, cut-off or contradictory record is reported as
  damaged, never as fine.
- `src/movies.py`: exact unreadable ranges per file; unknown sizes, unopenable files and folders, and links off the disc are listed
  instead of dropped; a marker shows a copy that was cut off; checksums are taken right after the copy, so later damage cannot be signed
  off; empty folders and folder dates are kept; a failed copy never removes what was there before.
- `src/fixity.py`, `src/cdarchive.py`, `src/recovery.py`: the health check covers movies and reports the two questions apart. The vault
  uses the same lists, so it can now tell a damaged movie from a good one.
- `src/station_ui.py`, `src/ui/index.html`: warnings for incomplete copies on the Movies page, in the health row and for friends.
- `tools/build_msi.py`, `tools/build_installer.py`: the new module is packaged.
- Tests: new `test_readrecord.py`, `test_movie_honest_copy.py`; more in `test_fixity.py`; Windows fixes in `test_linux_host.py`,
  `test_linux_mount.py`, `test_linux_dosbox.py`, `test_winerun.py`, `test_wine_flow.py`, `test_portal_backup.py`.
- Docs: CHANGELOG, README, ROADMAP, `docs/STATUS.md`, `docs/EXECUTION_LOG.md`, `docs/DVD-RIPPER-REFERENCE-ANALYSIS.md`.

Old archives keep working. Movies saved before 0.28.0 have no manifest and show as they were recorded, or as "nothing recorded".

## Test commands and results

| Where | Command | Result | Exit |
|---|---|---|---|
| Linux, Python 3.13, 0.27.2 | `python3 -m pytest -q tests` | 1,314 passed, 11 skipped | 0 |
| Windows 11, Python 3.10, 0.27.2 | `py -3.10 -m pytest -q tests` | 1,294 passed, 17 failed, 14 skipped | 1 |
| Linux, Python 3.13, `3c0abba` | `python3 -m pytest -q tests` | 1,363 passed, 11 skipped | 0 |
| Windows 11, Python 3.10, `3c0abba` | `py -3.10 -m pytest -q tests` | 1,347 passed, 27 skipped | 0 |

Commits after `3c0abba` change documents only. Runs along the way that failed: the first Windows start (exit 1, "No module named
pytest", because the test settings folder hid the user's packages), and two of 212 focused Linux tests during development (a count of older
folders and the order of the health report; both fixed in the code, not in the test).

Also run:
- FFmpeg end to end on Linux with a generated DVD, once clean and once with 65 unreadable sectors: both made an MP4; the second was marked
  `COMPLETED_WITH_READ_ERRORS` with the exact range, and `sha256sum -c` agreed with every file.
- Settings, Movies and Library pages in Chromium at 1440, 1000 and 390 px: nothing overlaps or is cut off, no duplicate control ids, no page
  errors. Saving and removing the VirusTotal key and saving the settings sent the right requests.

### The Windows failures

17 tests failed on Windows before this work, the five from the first handoff among them.
- Two were real bugs, now fixed: a stopped movie copy left its folder behind because its log was still open
  (`test_stop_while_copying_keeps_nothing`), and the health report could not be read in the Windows code page
  (`test_health_report_mentions_recovery`).
- Five needed only a portable check and now run on both systems: `test_installed_copy_uses_xdg_config`,
  `test_permission_message_names_the_cdrom_group`, `test_linux_work_folders_live_in_the_cache_not_tmp`,
  `test_download_is_checked_and_unpacked_safely`, and `test_backup_is_a_checked_private_copy_that_opens_on_its_own` (its owner-only file mode
  is checked on Linux, where the portal runs).
- Ten test things Windows does not have and are skipped there with the reason: `test_one_copy_lock` (fcntl), one that watches `/proc`, and
  eight that make Wine's `d:` folder. All ten run on Linux.

The full run does not hang: a few simulated-drive tests each take 40 to 95 seconds of plain computing on Windows.

## Security and preservation review

- Encrypted DVDs are refused before anything is copied. The app holds no decryption and loads no decryption library.
- Zeros in place of unreadable sectors are always counted as lost. `source_equivalence_verified` is always false, and a manifest that
  claims otherwise is rejected.
- Names in checksum lists and manifests that lead outside the disc's folder are ignored. Links on a disc that lead off it are not followed.
- The source disc is only opened for reading. Records are written to a temporary file and then swapped in.

## Outstanding requirement: libdvdcss runtime plugin

**Not implemented.** The request was for an optional plugin that loads libdvdcss. Its purpose is to decrypt CSS, which is circumvention of
an access control, so it was left out and nothing was put in its place. Encrypted DVDs cannot be archived with this app.

## Other known limits

- No scratched DVD in a real drive has been used yet. Read errors were simulated.
- The tests that need `par2`, `chdman` or `genisoimage` were skipped in the full runs above. With the tools installed on Linux, the files that
  hold them ran again: 87 passed, none skipped, exit 0. They have not run on Windows.
- The PC's Python 3.14 and 3.15 have no pytest, so Windows was tested with 3.10 only.

## Owner's local clone

`D:\GitHub\cd-archive-station`: the first session's changes and its handoff are committed there on the local branch
`handoff/2026-12-25-original` (`eaa496c`), byte for byte and not pushed, because they remove the CSS refusal. `main` was then
fast-forwarded from `73ad37f` to `f6f6764` (0.27.2). The working tree is clean.

## GitHub

- Branch `claude/movie-read-records`: `cfada5e` (the feature), `3c0abba` (linked folders, wording, Windows tests), then documents.
- Pull request [112](https://github.com/cmarvel1975/cd-archive-station/pull/112), squash merged as `fc9eb8a`. The self-hosted test run passed on the
  branch and again on main (run 51792340383). The Codex review did not run: its usage limit was reached.
- Release run 51792340459 published v0.28.0 (MSI, fallback installer, .rpm, .deb) on GitHub and on the staff portal.
- No issue was closed or changed; none were open. No force-push.

## Health check on the released version

Run on DigiDesktop with 0.28.0 on 2026-12-25 at 09:02 local time, reading every file: 44 disc folders, 191 files (47.5 GB) unchanged,
0 changed, 0 missing. As read from the discs: 22 proven, 13 with parts not read or not proven, 9 with nothing recorded. The report names
the 13.

## Next steps

1. Copy one scratched home-video DVD and compare the Movies page with its `recovery-manifest.json`. This is the missing real-disc proof.
2. Put the discs listed in LIBRARY_HEALTH.md back in when convenient and use "Read damaged parts again".
3. Update the Fedora PC when it is next used.
