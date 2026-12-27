# Project status

The one page that says where CD Archive Station stands. The detailed capability matrix (what each media
type can do and how it was proven) is in [ROADMAP.md](../ROADMAP.md); what changed in each release is in
[CHANGELOG.md](../CHANGELOG.md); how each piece of work was decided and checked is in
[EXECUTION_LOG.md](EXECUTION_LOG.md).

_Last updated: 2026-12-27, release candidate 0.29.0 prepared. Latest public release is 0.28.1 (published 2026-12-27). DigiDesktop production installation was not changed during this candidate validation; 0.29.0 is not yet published. Staff portal live at software.geneticrx.online.

## Where it runs

| Target | Package | State |
|---|---|---|
| Windows 10/11 desktop | MSI from GitHub Releases, in-app update; from 0.26.0 only from the staff portal, to activated PCs | v0.28.1 released; v0.29.0 candidate under validation, not published |
| Fedora / Ubuntu / Debian desktop | .rpm / .deb from GitHub Releases | Released; installed on a Fedora PC each release |
| Phone or tablet | The same app page, laid out for 390–820 px screens (opened on the PC's own address) | Layout checked in Chromium at phone and tablet widths; there is no separate mobile app |
| Web (public) | None by design | The app is a local program; friends reach a shared library through the guest page only |

## What it does today

- **Disc Reader:** exact images of data and mixed-mode CDs (raw BIN/CUE or ISO), deep reads with C2 and
  EDC/ECC checks, re-reads of damaged sectors, a per-file damage list, redump/AccurateRip/CTDB matching.
- **Downloaded images:** CUE/BIN, ISO, CCD, MDS, NRG, ECM, CHD and archives; DVD-ROM ISOs up to a dual-layer
  DVD are filed byte for byte (since 0.25.3) and compared with redump.org (0.25.4).
- **Repair:** fixes damaged files from proven online or local copies; the original is always kept.
- **Libraries:** Disc Library (cover cards), Book Library (folders, PDF preview, EPUB to PDF), Audio Library
  (artist/album or whole collections), Movie Library (DVD/VCD/home-video access copies; optional user-supplied DVD runtime supports validated UDF title layouts).
- **Internet Archive:** search and download with a queue, resume, segmented multi-server downloads and a live
  connections view.
- **Play:** mount and play, DOSBox and Wine helpers, patches per game with a virus check.
- **Activation (0.26.0):** opens on an Activate screen until a staff key from software.geneticrx.online
  works; daily check, 7 days offline; updates only from the staff portal.
- Helper programs (0.26.1): from the staff portal's pinned copy first (portal/mirror.json), outside site only as fallback.
- **Friends:** invite-code guest page over a Cloudflare quick tunnel, approvals, segmented resumable downloads,
  and a direct station-to-station path.
- Friends (0.26.1): whole library offered with honest status, file-browser view (category roots + folders),
  invite codes that never expire and can be edited, re-issued or revoked.
- Problem reports (0.26.1): to the staff portal with the activation token (Admin > Problem reports,
  `server.py reports`); no GitHub integration left in the app.

- **Vault (0.27.0):** a proven second copy of the library on an external disk, NAS share or synced cloud folder,
  with SHA-256 after writing, older versions kept, nothing deleted, a 30-day re-check and a restore test.

- **Movie copies say what they lack (0.28.0):** each movie disc has a recovery-manifest.json with every unreadable
  range, and the library health check covers movies. It reports "unchanged since saved" and "read completely" apart.

## Quality

- 1,468 automated tests across 147 files; Windows full suite: 1,468 run, 27 skipped, 0 failures; GitHub Actions runs them on every pull request and before every
  release, on the project's own self-hosted runner.
- Accessibility: axe-core finds 0 violations on 13 screens in dark and light themes (2026-12-24).
- Security: local server needs the loopback address and a per-run token, and the app page runs only its own script (nonce CSP, 0.25.4); guest server has a strict CSP,
  HttpOnly/SameSite cookies and per-request download tokens. Last review 2026-12-24 (see the execution log).

## Known gaps

- DVD UDF layouts outside the supported Type-1 partition maps and recorded short allocation extents are rejected safely; the reader never guesses physical LBAs.
- Movie read-error handling is proven with simulated errors and real FFmpeg runs, not yet with a scratched DVD in a drive.
- Audio CD as its own media type, Blu-ray, DVD-Audio, sessions after the first on CD-Extra.
- Video preview of resolution, frame rate and codec before encoding.
- Vault straight to cloud storage (rclone) and an online vault server for authorized downloads (owner, 12-25: later).
- Sector-level merge of reads from two drives; .sub sub-channel files.
- Hardware checks happen on one drive model (LG GT50N); a drive capability matrix is still to be written.
