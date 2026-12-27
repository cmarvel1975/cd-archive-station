# Execution log

A permanent record of each piece of work: what was wrong, what was looked at, which options were weighed,
what was chosen and why, how it was checked, and where it shipped. Newest first. Roles are the review
roles one engineer played in turn (proposer, challenger, tester, reviewer); they are not separate people.

"Verified" means checked on the real app on a real PC, not only by unit tests. Anything not checked that way
says so.

---

## T-2026-12-27 · Keep public releases behind successful staff-portal publication

- **Finding:** the Release workflow created the public GitHub Release before publishing the same version to the staff portal. If the portal token was missing, the portal was unavailable, or an upload failed, the workflow could leave a public release while activated installations still had no update. That contradicts the release ordering recorded for the activation system.
- **Decision:** build artifacts, publish the complete version to the staff portal, and only then create the public GitHub Release. A portal failure now stops the workflow before public release publication. Partial uploads remain non-live because the portal makes a version live only in its final release call.
- **Verification:** add a regression test asserting portal publication is ordered after packaging and before public release creation. GitHub Actions will run the complete suite on this PR.
- **Scope:** workflow ordering only; no version bump, release, portal deployment, or merge performed.

## T-2026-12-24-09 · Staff portal, activation keys, updates only from the portal (0.26.0)

- **PRs:** #103 (portal), #104 (app 0.26.0). Not released yet: the portal needs its DNS name first.
- **Ask (owner, 21:51–21:56 UTC):** make the repository private; serve updates from our own servers for staff;
  an internal, not-for-sale site on a geneticrx.online subdomain about our software (CD Archive Station,
  Dead Zombie Mining Co., LGO) with an admin section, a staff portal with downloads, and a registration key
  that unlocks activation and updates, so a leaked copy is useless.
- **Decision:** `software.geneticrx.online` on the portal server (10.36.12.2:8813) behind the nginx proxy.
  Stdlib + SQLite like the app, no JavaScript on the site, strict CSP. Staff only by admin invite. One key per
  person, up to 3 PCs, stored only as a hash and shown once. Each PC trades the key for its own token; the app
  checks it daily and works 7 days offline. The update feed keeps GitHub's shape, so the updater's SHA-256 and
  size checks are unchanged. The release runner uploads each version with a token that lives only on the runner.
  **Order matters:** the app is not released until the portal answers on HTTPS, or both PCs would lock with no
  way to activate; the repository goes private only after both PCs update from the portal.
- **Not done, on purpose:** the app does not decrypt CSS-protected DVDs (owner asked the same evening). The
  local lock is a deterrent (the app is Python source); the real protection is on the server: no key, no
  download, no updates.
- **Tests:** `tests/test_staff_portal.py` (11), `tests/test_activation.py` (11, one against the real portal),
  `tests/test_activation_app.py` (8), `tests/test_publish_portal.py` (2), packaging test for `ui/activate.html`.
  Real app started with `--no-window` against a local portal: locked page and 403 on `/api/state`, bad key
  refused, good key unlocks, update published on the portal shows up, sign-out locks again. Chromium
  click-through of the Activate screen (CSP on, dark/light, 1440/390) and Settings > Updates: 53/53;
  axe-core 0 violations. **Deployed:** portal running on the portal server, reachable from the proxy; port-80
  vhost staged. **Blocked:** DNS record (owner, Cloudflare), then certificate.

## T-2026-12-24-10 · Linux window black under GPU mining (0.25.5)

- **Report (owner, 22:30 UTC, Fedora PC):** while GPU mining, parts of the window went black or transparent and
  elements overlapped or were cut off, worst maximized or resized (screenshot: top two thirds black).
- **Cause (checked on the PC):** the window is Google Chrome in app mode, drawing on the GPU; the GTX 1080 Ti had
  10.6 of 11.2 GB of video memory in use by the miner. Chrome then can't get memory for its drawing tiles.
- **Decision:** the app's own window (its own profile) starts with `--disable-gpu --disable-gpu-compositing`;
  the person's normal browser is untouched. Windows (Edge) unchanged: no report there.
- **Tests:** `WindowTests.test_app_window_draws_without_the_gpu`. To verify: the owner maximizes and resizes the
  window on the Fedora PC while mining after installing 0.25.5.

## T-2026-12-24-08 · Strict script policy for the app page (0.25.4)

- **Branch:** `claude/overnight-2`
- **Roles:** proposer, challenger (security), tester (Chromium click-through), reviewer
- **Problem:** the page allowed inline code, so any text that ever reached the page unescaped could run as
  script with the app's token. 31 buttons were wired with inline `onclick="fn('${esc(name)}')"`: the browser
  decodes `&#39;` back to `'` before running it, so a game name with an apostrophe broke those buttons.
- **Debate:** (a) `script-src 'unsafe-inline'` plus other limits: rejected, it leaves the main hole open;
  (b) a per-response nonce and no inline handlers: chosen. Inline styles stay allowed (279 style attributes;
  styles can't run code).
- **Decision:** buttons carry `data-act` + `data-args` (JSON) and one document listener calls only a fixed list
  of functions; image error handlers became `data-onerr`. The server adds a fresh nonce to the page's one
  script and sends `default-src 'self'; script-src 'nonce-…'; img-src 'self' data: blob: archive.org;
  connect-src 'self'; frame-src archive.org; object-src 'none'; base-uri 'none'; form-action 'none';
  frame-ancestors 'none'`.
- **Tests:** server test checks the nonce, the policy parts, a new nonce per load, and that the page has no
  inline handlers (failed before, passes after). Chromium under the same policy: all 13 screens load with 0
  policy refusals; Rename form opens, Rename/Mount & Play/Logs/Play-tools buttons call their functions with
  the right arguments; a name with ' and " arrives intact; injected inline code is refused (2 refusals, did
  not run); missing archive.org thumbnails still hide. axe-core still 0 violations.

## T-2026-12-24-07 · redump.org check for DVD images (0.25.4)

- **Problem:** DVD images filed by 0.25.3 were never compared with redump.org.
- **Research:** the owner's redump PC datfile (2026-12-21) has 11,466 single-`.iso` entries (DVDs). The owner's
  Box Office Bust download is 4,276,420,608 bytes; redump's USA/Canada entry is 4,252,434,432, so that one is a
  different pressing or a changed image and correctly stays "not in redump.org's list".
- **Decision:** size + SHA-1 match of the ISO against the datfile, same as CD tracks; match = VERIFIED.
- **Tests:** 2 new tests (match, no match) failed before, pass after.

## T-2026-12-24-06 · DVD-ROM game downloads refused (0.25.3)

- **Branch / PR:** `claude/overnight-1` (same PR as T-05)
- **Roles:** proposer, challenger, tester
- **Problem (found on the owner's PC):** a queued 4.28 GB DVD game download from the Internet Archive finished,
  then failed with "The image claims more than a CD can hold; not imported." Every image went through the CD
  converter, which caps a disc at 500,000 sectors.
- **Debate:** (a) raise the cap and still convert to raw 2352-byte CD sectors: rejected, a DVD has no CD
  sectors and the made-up EDC/ECC would pretend to a check that never happened; (b) file a DVD image as the
  same ISO, byte for byte, with the hash list: chosen. Only a bare .iso/.img of whole 2048-byte sectors,
  bigger than a CD and no bigger than a dual-layer DVD, with an ISO 9660 or UDF descriptor at sector 16
  counts as a DVD; anything else keeps the CD path and its checks.
- **Files:** `src/imageconv.py` (`is_dvd_iso`), `src/importer.py` (`_file_dvd`, `imported_text`, scan),
  `src/station_ui.py` (honest finish messages), `tests/test_import_dvd.py`.
- **Tests:** 5 new tests failed before, pass after; import, archive.org and queue tests still pass.
- **Remaining:** the owner's failed job must be retried after the update (it downloads again); redump.org DVD
  matching is not done for DVD images.

 Accessibility and local server hardening (0.25.3)

- **Branch / PR:** `claude/overnight-1` → PR (see release notes for 0.25.3)
- **Roles:** proposer, challenger (security), tester (axe-core, unit tests), reviewer
- **Problem:** no automated accessibility audit had been run on the redesigned screens; the app's local web
  server had not had a security read since the sharing and audio features were added.
- **Research:** axe-core 4 over 13 screens × dark/light × 390/768/1440 px against the mock API; bandit 1.9.4
  over `src/`; a line-by-line read of every file-serving path (`/api/art`, `/api/book`, `/api/song`,
  `/api/tree`, `/api/logs`), the request checks (`Host`, `X-Token`), the guest sharing server and the
  pasted-picture download.
- **Findings (accessibility):** light-theme gold buttons had white text at 2.1:1; small green/orange badges
  at 4.3:1; 4 drop-downs without a name; empty table headers; poster titles were headings inside buttons;
  shelf buttons claimed a list role; the Friends tab count was 3.4:1.
- **Findings (security):** nothing critical. Smaller gaps: the page token was compared with `!=`; the page sent
  no frame or referrer protection although its address holds the token; `/api/logs` did not check the package
  name (authenticated callers only, but it could read a report outside the library); a negative or non-number
  `Content-Length` was not refused cleanly; a pasted picture link could redirect to the home network.
  Bandit's high/medium hits were reviewed: SHA-1/MD5 are used for redump/archive.org checksums (not security);
  zip extraction already checks every path; XML parsing is from local UPnP/EPUB data with expat's built-in
  entity limits; `0.0.0.0` binding is the direct-download server by design (TLS + per-request token).
- **Debate:** a full Content-Security-Policy on the app page was proposed and rejected for now (the page uses
  inline scripts and handlers; a broken page is worse than the gap, and the token + Host checks already block
  other sites). `frame-ancestors 'none'` alone was taken.
- **Decision:** fix every axe finding; add nosniff to every answer; frame/referrer protection on the page;
  constant-time token check; package check on `/api/logs`; clean 400 for bad lengths; re-check every redirect
  of a pasted picture link.
- **Files:** `src/ui/index.html`, `src/station_ui.py`, `src/artwork.py`, `docs/design/BRAND.md`,
  `tests/test_brand.py`, `tests/test_local_server_hardening.py`, `tests/test_artwork.py`, `ROADMAP.md`,
  `docs/EXECUTION_LOG.md`, `docs/STATUS.md`.
- **Tests:** new tests failed before the fixes (4 accessibility, 4 server, 1 redirect) and pass after. axe:
  0 violations on every screen and theme. Click-through and overlap checks: clean.
- **Remaining:** a full CSP for the app page; per-file bad-sector counts in the read report (roadmap item).

## T-2026-12-24-04 · Library health row and icon buttons (0.25.2)

- **PR:** #100, merged `bb23f06`. Released and installed on both PCs.
- **Problem:** owner: "the top green bar looks bad"; crowded headers read better as icon buttons with tooltips.
- **Decision:** one slim status row with a tools menu; header actions as icon buttons with tooltip and label.
- **Tests:** `HealthBarTests`; click-through in Chromium (menu opens, stays on screen on a phone, closes after
  a pick). **Verified** on the owner's PC after install.

## T-2026-12-24-03 · Icons refresh after an update (0.25.1)

- **PR:** #99, merged `726bba5`. Released and installed on both PCs.
- **Problem:** the desktop and taskbar kept the old icon after 0.25.0 (Windows icon cache).
- **Decision:** once per version, ask Windows to redraw icons (`ie4uinit -show` + `SHChangeNotify`); window
  favicon from the new logo.
- **Tests:** `tests/test_icon_refresh.py`. The refresh ran on the owner's PC (marker file written); the owner
  has not yet confirmed what the desktop shows (not verified by sight).

## T-2026-12-24-02 · Rebrand: new look, same name (0.25.0)

- **PR:** #98, merged `957ec7d`. Released and installed on both PCs.
- **Decision:** design tokens, gold-arc logo and app icon (owner's pick), cover-card libraries, Home shelf,
  empty states, phone layout. Docs in `docs/design/`.
- **Tests:** `tests/test_brand.py`, overlap checks on 13 screens × 3 widths. **Verified** with a screenshot of
  the real app showing the owner's real covers.

## T-2026-12-24-01 · Live download connections (0.24.0)

- **PR:** #97, merged `3a05ef1`. Released and installed on both PCs.
- **Problem:** owner asked how to see that big downloads really come in pieces from several servers.
- **Decision:** a Connections panel and log fed by the downloaders. CI caught a duplicate "done" row when two
  servers sent the same last piece; fixed so only the first counts.
- **Tests:** `tests/test_multiget.py` checks each piece is done once. **Verified** on a real archive.org
  download: 4 connections over 3 servers.

## T-2026-12-24-11 Staff portal forms said "Forbidden" (owner, 22:48 UTC)
- Cause: pages sent Referrer-Policy no-referrer, so Chrome sent "Origin: null" on form POSTs and the same-origin check refused them (nginx log: POST /invite/... 403).
- Fix: Referrer-Policy same-origin (the Origin check still refuses null and other sites). Test test_browsers_send_their_origin_on_our_forms failed before, passes after; portal + activation tests 26 passed.
- Deployed to the portal server 22:5x UTC (server.py sha256 b7e02a6d..., previous copy server.py.prev2). Verified through Cloudflare from the Fedora PC: invite accepted (303), sign-in (303), portal page shows My activation keys. Throwaway check account switched off, audit kept.

## T-2026-12-24-12 Downloads page + all helpers from our portal (owner, 22:53-22:54 UTC) — 0.26.1
- Owner asked: a portal download page for setup files (installers, patches, etc.) and "make sure all updates are hosted on our portal so there is no issues with updating versions or dependencies".
- Decision: app updates already come only from the portal (0.26.0). Every helper the app or installer downloads is now mirrored on the portal and pinned (portal/mirror.json, 13 programs); the app asks the portal first and the outside site only as fallback, so a pinned version can't drift. Live data services (MusicBrainz, AccurateRip, redump.org DAT, PCGamingWiki, archive.org, cover art) can't be mirrored. Only Python and redumper are public (needed before activation); the rest need an activated PC or a staff session (internal use).
- Portal: /downloads, /api/v1/mirror, `server.py mirror --list`, publish_portal.py --product. Tests: test_portal_downloads (5, failed first), portal suite 20 passed. Chromium 1440/390: no sideways scroll, axe 0, no console errors. Deployed at 0552f57 (hashes match), mirror sync running on the portal server.
- App: tools._get portal-first (tools.MIRROR, set in station_ui and cdarchive main); both Windows installers Get-FromPortal for Python + redumper (signature/digest checks kept). Tests: test_helpers_from_portal (7, failed first); 79 helper/installer tests pass; both installer scripts parse with 0 errors on DigiDesktop; DigiDesktop fetched the portal's redumper release JSON through Cloudflare.
- Also 0.25.3 published to the portal from gameserver-1 (proves the release step's upload path through Cloudflare).

## T-2026-12-25-01 Shared Audio Library was invisible to friends (owner, 00:19 UTC) — in 0.26.1
- Cause: share_catalogue only offered discs, movies and books; the receiving side (network.COPY_NAMES, valid_package, network_file) had no place for Audio Library items either.
- Fix: albums (audio/<Artist>/<Album>) and collections (audio/<Collection>) offered as copy "audio"; friend side accepts audio names (each part = audiolib.clean), files them into its Audio Library (record required, never overwrites), have_local knows them; audio downloads may be up to 512 GB (RAP US ~76 GB; discs stay 10 GB). Friends search shows Album / Collection / Music.
- Tests: test_share_audio_library (6, failed first); share/network suites 56 passed. Chromium Friends search 1440/390: rows read "Album | Music", "Collection | Music", no sideways scroll, no page errors.
- Also staff portal: IP-only one-time sign-up (open-signup); Shbour signed up from it and was made admin at the owner's request (audit kept).

## T-2026-12-25-02 Friends saw about one title each (owner, 00:27 UTC) — in 0.26.1
- Cause (DigiDesktop /api/share, 0.25.5): 1 package offered, 18 hidden; share_catalogue offered only VERIFIED/REPAIRED/PROTECTED/FILES_VERIFIED discs, so IMPORTED and COMPLETED_WITH_ERRORS discs never showed, and audio was not offered at all.
- Decision: offer every read disc of a closed game with its real status (badge: Added, Has errors). Why: the owner asked to see everything they are authorized for; the status keeps it honest and "Verified only" still filters. FAILED discs and open games stay out.
- Tests: WholeLibrary in test_share_audio_library (failed first).

## T-2026-12-25-03 Folder browser for Friends' Libraries (owner, 00:28 UTC: "the search sucks ... file browser with each category as the root ... or a drop list that filters")
- Both done: category roots + friend's folders from the package path (books/<Folder>/..., audio/<Artist>/<Album>), breadcrumb, type drop-down, search inside the folder. Phone layout: Copy/Size/Status columns fold away.
- Chromium (/tmp/rb/browse.js, mock /api) 1440 + 390: root shows 4 category folders, Books > BattleTech > 2 books, Music > 2Pac + RAP US, search + Clear; no sideways scroll; no page errors.

## T-2026-12-25-04 Invite codes: never expire, edit, new code, revoke (owner, 00:29 UTC)
- share.Share.edit_invite / new_code; expires None = never (share.expired()); days 0..365; revoked invites can't be edited back. UI: edit opens in the invite row; new code and revoke need a second press.
- Tests: test_share_invite_edit (7, failed first). Chromium: editor, save, new code shown once, revoke; calls checked.

## T-2026-12-25-05 Problem reports to the portal, GitHub reporting removed (owner, 00:31 and 00:37 UTC)
- Portal: reports table, POST /api/v1/report (activation Bearer, 512 KB, 30/min per PC, repeats count up while open), Admin > Problem reports (+ Mark as fixed), `server.py reports [--open] [--since] [--limit]` prints JSON for AI diagnosis.
- App: bugreport.send posts to the portal (no GitHub code left in bugreport.py); failed tasks worth a look and crashes go on their own when activated and Settings "Send problem reports to the staff portal" is on (default); app log tail included; GitHub token box, /api/token and the GitHub crash switch removed.
- Tests: test_portal_reports (6) and test_bug_reports rewritten (failed first).

## T-2026-12-25-06 Release 0.26.1 failed (run 51700327539) — fixed in 0.26.2
- Cause: test_bad_reports_are_refused got BrokenPipeError on the runner (Python 3.14): the portal answered 400 to a 600 KB report without reading the body, then closed, while the client was still sending. Real bug for PCs sending a big report.
- Fix: body_json reads away a body up to 4x the limit before answering; bigger ones close the connection. New test sends headers, waits, then the body: failed (BrokenPipeError) without the fix, passes with it.
- 0.26.1 never published; version bumped to 0.26.2 so the release runs again.


## T-2026-12-25-07 Off-site vault (owner, 03:31-03:39 UTC: "valid off site backup ... near exact"; on a disk, not the USB key; Windows first; any remote storage later) — 0.27.0
- Decision: copy the library as plain files (not an archive format) to `<target>/CDArchiveVault/`, with SHA-256 checked after writing and a vault-own SHA256SUMS.txt. Why: restores need no app and no special tool; the 130 GB library fits an external disk; a NAS share or synced cloud folder is just another folder. Direct cloud APIs (rclone) are the next step; paid storage is the owner's call.
- Safety rules in vault.py: written to `.vaultpart` then renamed (a pulled cable never leaves half a file under the real name); a library image that fails its own read-time checksum never replaces the vault copy; changed files keep the old version in `_older/<date>/`; nothing is ever deleted from the vault; space is checked before copying; the library's own disk is refused (not off-site).
- Tests: test_vault (16) and test_vault_app (6, including the real cdarchive.py vault copy/verify/restore on a second file system); written first, failed on the missing module.
- Chromium (/tmp/rb/vault.js, mock /api) at 1440 and 390: library disk and too-small USB stick shown greyed with the reason, picking a disk shows its card, Copy to vault posts {action: vault, op: copy, drive}, progress bar and text while running, Stop shown, result and "check due" mark after; adding \\nas\backups by typing; no overlaps, no sideways scroll, every icon button has a tooltip and label, no page errors.

## T-2026-12-25-08 Settings > Updates layout (owner screenshot, 04:16 UTC: "put all the buttons with the buttons and the text with the text") — 0.27.0
- Status rows (Activation, Updates) in one bordered box; one button row below (Check for updates, Install update, Check activation, Sign this PC out at the right; wraps on a phone). "Check now" renamed "Check activation" so it says what it checks.
- Chromium (/tmp/rb/upd.js) at 1265 and 390: buttons on one row (phone: two), Check activation posts op check, Sign out still asks first, no sideways scroll. The mock's drive-card page error is mock-only (same before the change).

## T-2026-12-25-09 Protection recorded per disc (roadmap from the owner's 03:31 UTC ask: protected discs into the vault near exact) — 0.27.1
- src/protrecord.py reads each disc's own read_result.json / standard_read.json (protection name, protection_scan, marker files, physical-check flag); nothing new is read from the disc and nothing about the protection is changed.
- Shown in the disc details (station_ui.disc_info "protection"); PROTECTION_REPORT.md written atomically into the library before every vault copy, so the vault carries it.
- Tests: test_protection_record (4, written first) and test_vault_app now checks the report is in the vault.
- Chromium (/tmp/rb/prot.js, mock /api/disc) at 1440 and 390: SafeDisc disc shows a green "Kept as on the disc" line with the marker files; SecuROM disc shows an amber line asking to keep the original disc; no sideways scroll, no page errors.

## T-2026-12-25-10 Protection areas read to the end (owner, 07:07 UTC: "top focus on the copy protection mechanisms") — 0.27.2
- Finding (DigiDesktop, read-only check of the saved images): Mafia CD 1 had 9,436 sectors stored as the 0x55 stand-in, Battlefield 1942 discs 1 and 2 had 9,228 and 9,231. Their read results said why: protection area 10,000 sectors, read 564 / 922 / 921, unreadable 26-34, "time limit reached" (deep plan: 300 s). The other SafeDisc discs (Age of Myth 1-2, Hitman, Games Disk, Mafia 2-3) had only their 0-2 run-out sectors blank. Mafia CD 1 is the same size as redump.info's entry, so a finished area may match it exactly if this drive's unreadable sectors are the ones redump counts as errors.
- Decision: deep reads get the same 2 h area budget as max (the owner wants exact copies; ~600 unreadable sectors x ~10 s on the GT50N). Skipped predicted runs are trimmed from both ends (one failed read per side), so no readable sector is left as a stand-in. New finish_area() + `cdarchive.py refine --area` + "Finish the protection area" button for discs saved earlier.
- cdsector: ECC that differs from the standard is kept as read when the drive's C2 report says those bytes read cleanly (one read is enough); before, a single read had its parity rebuilt (Mafia CD 1: LBAs 314, 354, 567 inside the area). area_todo() also re-reads area sectors that had their parity rebuilt.
- Tests: test_protection_finish (8, written first and seen failing), test_protection_record (+3). test_protection_read's drive-time bound for a dense fake area raised from 600 to 1,800 s because of the edge trim (the naive read costs > 6,000 s).
- Not possible with this drive: reading the sectors SafeDisc makes unreadable (the GT50N has no scrambled/raw read). They stay stored the redump way.
- Home movies (owner, 07:38 UTC: home-made movie discs from proprietary software, saved before they become unreadable, viewable without a CD drive): the Movie Library already covers home DVD-Video, VCD/SVCD and loose video files (.MOD/.TOD, MPG, AVI, WMV, ...), keeping the originals and making MP4. Gap found: unfinalized DVD-VR discs (DVD_RTAV/VR_MOVIE.VRO), now scanned as kind "dvdvr", with the same scrambling check as DVD-Video and the IFO kept. tests/test_movie_dvdvr.py (3, failed first); a real FFmpeg MPEG-2 .VRO went through scan + backup to MP4 here.


## T-2026-12-25-11 Honest movie copies (owner's directive: take over the 12-25 handoff and finish DVD preservation) — 0.28.0

- Start: an uncommitted session on 0.12.0, 33 commits behind main (0.27.2). Its ideas were compared with today's code instead of being merged. Kept: per-file unreadable ranges in recovery-manifest.json, "source not compared" as a recorded fact, fixity kept apart from read completeness. Not kept: removing the CSS refusal (it made an encrypted disc run into hours of failed reads and zeros, and main refuses within seconds), the ASCII conversion of the health report (it destroyed real titles; a UTF-8 byte order mark solves the same problem), its Settings grid (main has a newer one).
- Found in 0.27.2 while comparing: the health check never looked at movies, so the vault could not tell a rotten movie from a good one; "Make the movie again" signed off whatever the original looked like by then; a file of unknown size became an empty file and an unreadable folder vanished, both silently; a power cut between two files looked like a finished copy; skipped ranges were undercounted; linked folders were dropped without a word.
- Challenge: is an "incomplete" flag on every unproven disc too loud? The wording is "could not be read or proven, keep the disc", and the health row stays neutral, not red. A damaged record is its own state, never "fine".
- Windows: 17 tests failed on 0.27.2 there. Two were real: a stopped movie copy left its folder and log behind (the log was still open), and the health report could not be read back in the Windows code page. The other 15 test Linux-only features (fcntl, /proc, O_NONBLOCK, owner-only modes, Wine's "d:" folder). Those that can run anywhere now do, the rest say why they are skipped.
- The "stalled" full suite is not a hang: a few simulated-drive tests take 40 to 95 s of plain CPU each on Windows.
- Checks and exact counts: CLAUDE_HANDOFF_2026-12-25.md. Settings, Movies and Library pages looked at in Chromium at 1440, 1000 and 390 px.
- Not done: libdvdcss plugin (declined, listed as an outstanding requirement); a physical scratched DVD.

## T-2026-12-26-01 Correct HEAD responses for portal file downloads — in progress
- Audit finding: the portal's `do_HEAD` dispatches through `do_GET`; file-backed routes used `send_file`, which wrote the file bytes after sending the headers. That violates HTTP HEAD semantics and can cause needless transfers or confuse clients probing download metadata.
- Fix: `send_file` now sends the same status and metadata headers for HEAD but returns before opening/writing the file. GET behavior remains unchanged.
- Regression test inspects the raw HTTP response because `http.client` intentionally hides response bodies for HEAD; it verifies an empty wire body and matching `Content-Length` / `X-Sha256` headers against GET.
- Verification on DigiDesktop / Windows 11, Python 3.15.2: portal-focused suite 32 passed; full suite 1,366 passed, 27 skipped, 0 failures (871.971 s); Python compilation passed; `git diff --check` passed. The suite emitted existing `ResourceWarning`s in unrelated code/tests, but no test failures.
- Branch `fix/portal-head-file-responses`; based on `354ce294d0ee53d2576cb7e559e41170bbe6148f`. PR/CI not yet created. `vendor/` remains untracked and untouched.
\n### Follow-up — backup regression test import path\n- CI run 51996364640 completed with 1,364 passing tests and one error in the new backup regression test: its mock targeted `portal.sqlite3.connect`, but the test imports the module as `server`.\n- Corrected the patch target to `server.sqlite3.connect`; the production backup change was not implicated by this failure.\n- Re-running the complete suite on the updated PR head.\n\n## T-2026-12-26-portal-release-upload-cleanup\n- Finding: portal release uploads used a predictable shared `.part` filename and removed it only for a short read or digest mismatch. An interrupted stream/write could leave an incomplete file; concurrent uploads to the same filename could collide.\n- Change: use a unique same-directory temporary file, verify the declared byte count and SHA-256, atomically replace the final file only after verification, and remove staging files on every exceptional exit.\n- Regression: `tests/test_portal_upload_cleanup.py` simulates a stream failure after partial data and verifies no staging file remains and the previous verified release remains unchanged.\n- Verification: GitHub Actions pending; no local Windows execution available in this session. PR #119 is draft and unmerged.\n\n## T-2026-12-26-portal-mirror-temp-cleanup\n- Finding: mirrored helper objects were staged under a predictable temporary name. A failed replacement could leave staging data behind, and the write path did not isolate concurrent staging attempts.\n- Change: stage each mirror object in a unique temporary file in the mirror directory, atomically replace only after the write completes, and remove the temporary file on failure.\n- Regression: `tests/test_portal_mirror_cleanup.py` forces `os.replace` to fail and verifies no temporary file and no database row remain.\n- Verification: GitHub Actions run #212 passed; PR #120 remains draft and unmerged.\n\n## T-2026-12-26-portal-release-retention-consistency\n- Finding: release retention deleted old files before deleting the corresponding database rows. A locked file could make publication report failure after the new release was already live, while stale catalog rows referred to partially deleted files.\n- Change: remove expired release rows first, then best-effort delete old files; tolerate per-file and directory-scan `OSError`. An unreferenced leftover file is safer than stale metadata or a false publish failure.\n- Regression: `tests/test_portal_release_retention.py` forces deletion of an old asset to fail and verifies the new release remains live, the old row is gone, and the undeletable bytes are merely orphaned.\n- Verification: GitHub Actions run #218 passed; PR #121 remains draft and unmerged.\n\n## T-2026-12-26-portal-mirror-cache-integrity\n- Finding: mirror sync trusted a cached helper when the database SHA matched the manifest and the file existed. Same-size corruption of the actual cached bytes could therefore bypass the pinned upstream fetch.\n- Change: hash the cached file before accepting a cache hit; missing, unreadable, or mismatched bytes fall through to the existing pinned digest-verified fetch-and-replace path.\n- Regression: `tests/test_portal_mirror_cache_integrity.py` proves corrupted bytes are repaired and valid cached bytes are reused without fetching.\n- Verification: GitHub Actions run #219 passed; PR #122 remains draft and unmerged.\n\n## T-2026-12-26-vault-copy-cache-integrity\n- Finding: incremental off-site vault copy treated a destination as unchanged using only size and modification time. Same-size corruption of the vault file could be retained indefinitely when a separate verify pass had not marked it bad.\n- Change: verify the destination bytes against the indexed SHA-256 before counting the file unchanged; unreadable or mismatched data is recopied through the existing verified copy path.\n- Regression: `tests/test_vault.py` corrupts a vault file without calling `vault.verify()` and confirms the next incremental copy repairs it.\n- Verification: GitHub Actions run #220 passed; PR #123 remains draft and unmerged.\n\n## T-2026-12-26-vault-restore-test-no-clobber\n- Finding: restore testing used predictable scratch filenames inside the caller-supplied work directory and then deleted them. A pre-existing file with the same generated name could be overwritten and removed.\n- Change: create a unique temporary scratch directory beside the requested work path, keep every test copy inside it, and remove only that run-specific directory.\n- Regression: `tests/test_vault.py` pre-creates the legacy collision filename and verifies its contents and containing directory survive.\n- Verification: the initial CI run exposed a test callback signature error; corrected to accept both the file list and selected count. Updated full suite is running; PR #124 remains draft and unmerged.\n
## T-2026-12-27 · UDF 1.02 physical DVD compatibility

- **Finding:** the first live Windows 11 DVD validation (PEE_WEES_BIG_ADVENTURE, optical drive F:) exposed three valid UDF layouts the initial mapper rejected: a 132-byte Extended Attribute Space with the UDF 1.02 no-application-attributes end marker at byte offset 131; File Identifier Descriptor CRCs covering their 4-byte alignment padding; and a parent-directory FID with both Parent and Directory bits set (0x0A).
- **Changes:** accept the UDF 1.02 final-byte EA-space sentinel while continuing to validate all actual attributes; validate FID CRCs against the bounded padded descriptor (still never allowing a CRC to consume the next FID); and require the Directory bit on a parent FID that identifies a directory. Added regression tests for each case, including the physical disc's exact EA-space lengths and offsets.
- **Physical validation:** movies.scan() identified title set 1 (1:31:19, 28 chapters) and title set 2 (22:34). The UDF mapper opened the disc and mapped six VOBs. Decrypted VIDEO_TS/VTS_01_1.VOB through the production UDF/libdvdcss stream path: exactly 1,073,739,776 bytes written, SHA-256 7d7077ecc71c3ea4b0d6f2a827d2aef644b51b3f819ca6051dda4389e3649233. The temporary output was removed after verification; the source disc and vendor files were not modified.
- **Focused Windows verification:** 66 UDF tests, 7 libdvdcss adapter tests, 8 DVD/UDF source tests, and 6 UDF stream tests passed (87 total). Full GitHub Actions verification for the latest PR head is queued.
- **Scope:** draft PR only; no merge, version bump, portal deployment, or release performed.

## T-2026-12-27 · 0.29.0 release-candidate build and Windows install smoke test

- **Candidate:** prepared local version 0.29.0 on release-candidate/0.29.0. Updated VERSION, application version constants, PowerShell installer version, README badge, changelog, roadmap, and current status. Public documentation no longer uses the retired terminology; technical runtime documentation remains specific about the optional library.
- **Windows verification:** full integrated suite on DigiDesktop: 1,463 tests run, 27 skipped, 0 failures. Python compileall passed; git diff --check passed; focused version-consistency and release-workflow tests passed.
- **Installer build:** tools/build_installer.py generated dist/Install-CDArchiveStation-0.29.0.ps1 (813,254 bytes), SHA-256 6B2BF090660C4A60CB548E8E3169496ED5A7DCF1809F2000C7DF5EEF2D68D9A6. PowerShell parser accepted the generated script.
- **Isolated install:** ran the installer with a dedicated install directory and library path, no shortcuts, and the Redump database skipped. The installer installed the complete application payload, obtained Redumper b779 and verified its published SHA-256, detected the physical DVD drive F: and volume label PEE_WEES_BIG_ADVENTURE, compiled all application modules, parsed the GUI script, and passed the CD Archive Station status and Redumper help checks.
- **Runtime smoke test:** imported the installed application modules and confirmed version 0.29.0. Started the isolated UI server with --no-window; the local activation page returned HTTP 200 and 7,174 bytes. Stopped the test server. The physical source disc was not modified.
- **Scope:** release candidate only. No PRs merged, no public release/tag created, and no production installation or deployment performed.

## T-2026-12-27 - 0.29.0 candidate integrates the 0.28.1 shutdown fix

- Main advanced after the candidate was cut. Integrated the intervening shutdown/tray fix into release-candidate/0.29.0, preserving the candidate version at 0.29.0 and recording the intervening 0.28.1 fix in CHANGELOG.md.
- The app now allows exit while library sharing is enabled, waits only for disc reads, movie copies and station transfers, stops the guest server and tunnel on exit, and keeps the sharing preference for the next start. The tray receives its owner process ID and exits if that process ends, preventing stale icons after a crash or restart.
- Added regression tests for sharing not blocking exit, the three real exit blockers, tunnel shutdown without changing the sharing setting, and tray process ownership.
- Windows 11 / Python 3.15.2 full suite: 1,468 tests run, 27 skipped, 0 failures (891.561 s). Version consistency: 2 passed; release-workflow ordering: 1 passed; compileall passed; git diff --check passed.
- Existing ResourceWarnings from legacy file handling/tests remain non-fatal. No physical disc was read or modified during this shutdown-only integration.
- Candidate remains draft/unreleased; no PR merge to main, public tag/release, or production deployment performed.

## T-2026-12-27 - 0.29.0 post-integration installer validation

- Rebuilt the Windows PowerShell installer after integrating the shutdown/tray fix: dist/Install-CDArchiveStation-0.29.0.ps1, 814,010 bytes, SHA-256 F96C7DFD97E2B24243A712108A7D83E8A905BDF129B7FFE807C9638DBD480931. PowerShell parser passed.
- Isolated install completed with no shortcuts, no helper downloads, and Redump database download skipped. It installed all application modules, verified the published Redumper b779 SHA-256, detected the physical drive and DVD volume label, compiled all modules, parsed the GUI script, and passed status/Redumper checks.
- Installed module imports confirmed version 0.29.0. The isolated local UI returned HTTP 200 with 7,174 bytes. Its Python server process was stopped and a process query confirmed no station_ui.py server remained.
- The installer test used separate _install-smoke-0.29.0-mainfix and _library-smoke-0.29.0-mainfix directories; source disc and vendor files were untouched.

## T-2026-12-27 - 0.28.1 public release confirmed

- GitHub now lists v0.28.1 as a published, non-draft, non-prerelease release dated 2026-12-27, with Windows MSI and PowerShell installer plus Debian and RPM packages.
- Updated docs/STATUS.md to identify 0.28.1 as the latest public release and distinguish it from the unpublished 0.29.0 candidate.
- No production update was installed as part of this validation.

## T-2026-12-27 - isolate the library-move test from user disc history

- The integrated Windows suite exposed a test-isolation defect: tests/test_library_move.py calls cdarchive.cmd_move(), which legitimately writes remembered disc labels to cdarchive.KNOWN_FILE. The test had not redirected that path, so two blank-serial fixture records were appended to the live DigiDesktop known_discs.json.
- Restored the live file by removing only the two test-created records (MAFIA_CD_1| and Mafia_cd_2|, both with blank serial and the exact 2026-12-27 06:49:59 test timestamp). All 39 pre-existing records were preserved. A pre-cleanup snapshot was retained beside the file.
- Fixed the test fixture to redirect KNOWN_FILE into its TemporaryDirectory and assert that the remembered labels are written there. Targeted library-move tests: 21 passed; guided disc-set tests: 24 passed. Live known_discs.json SHA-256 remained unchanged across both reruns: 9e26760ccc5838854d7fdd73407290b554f7b184ed1eb5412b81958f7473c4d5.
- Full-suite rerun with the isolation fix: 1,468 tests run, 27 skipped, 0 failures (862.747 s). Live known_discs.json SHA-256 remained unchanged at 9e26760ccc5838854d7fdd73407290b554f7b184ed1eb5412b81958f7473c4d5; no test-runner or station UI processes remained.
