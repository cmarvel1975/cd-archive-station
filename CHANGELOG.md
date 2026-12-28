# Changelog

## [0.29.0] - 2026-12-28

### Added
- Optional DVD access runtime for supported UDF-based DVD-Video title layouts; VOB access copies carry explicit provenance and are not represented as raw-sector images.
- UDF 1.02 compatibility for extended-attribute end markers, aligned file-identifier CRCs, and parent-directory entries.

### Fixed
- Portal backup connections close reliably after failures; release uploads and mirror staging use unique temporary files and atomic replacement.
- Release retention and mirror cache integrity remain consistent when cleanup fails or cached bytes change.
- Incremental vault copies detect same-size corruption; restore checks use isolated temporary directories.
- Portal HEAD responses and CLI SQLite store lifecycle are consistent with normal GET/command behavior.
- Release workflow publishes the staff-portal package before creating the public GitHub release.

## [0.28.1] - 2026-12-27

### Fixed
- **The app would not close while it shared the library.** Exit counted sharing as an operation still running, and sharing never ends by itself, so the tray's Exit only ever said "CD Archive Station is busy". Exit now waits only for a disc read, a movie copy or a transfer from another station, and names which one. It stops the guest page and its Cloudflare tunnel on the way out. Sharing stays switched on in the settings and comes back on at the next start.
- **An old tray icon could stay forever.** A tray left by an app that crashed or was ended saw the new app's port file and never left, so two icons showed. The tray now also leaves when the app process that started it has ended.
- The tunnel program (cloudflared) no longer outlives the app when the app stops in any other way.


## [0.28.0] - 2026-12-25

### Added
- **Every movie disc now carries a record of what it gave.** `recovery-manifest.json` lists each file with its size, date and SHA-256, and the exact position of every part that could not be read and was left blank. It also lists files and folders the disc would not open. A movie copy is never called verified: at best it says "read without errors, not compared with the disc".
- **The library health check now covers movies.** Until now it skipped the movies folder, so a movie that went bad on the hard disk was never noticed. The vault had the same gap: a damaged movie could have replaced its good copy there. Both are closed.
- **The health report answers two questions apart:** did a saved file change since it was saved, and was the disc read completely in the first place? A good checksum no longer hides that a copy has blank parts. The Disc Library's health line and LIBRARY_HEALTH.md name the discs to keep.

### Fixed
- A file whose size the disc could not tell was saved as an empty file without a word. It is now an error, or, for a DVD menu, a listed "not copied" file.
- A folder on a disc that could not be opened was left out without a word. It is now listed and the copy is marked as not complete.
- A copy cut off by a power cut exactly between two files looked like a finished one. It is now recognised and read again.
- "Make the movie again" signed off whatever the saved original looked like by then. The checksums are now taken right after the disc is copied, so later damage shows up.
- An older saved original with a long unreadable area was counted with too few unreadable sectors.
- A failed copy no longer removes files that were already in the disc's folder, and on Windows it no longer leaves an empty folder with a log behind.
- Empty folders (a DVD's AUDIO_TS) and folder dates are kept.
- A disk error in one file no longer stops the whole health check. An empty checksum list no longer counts as "all fine".
- A friend you share with now sees "Has errors" on a movie whose original has blank parts.
- LIBRARY_HEALTH.md shows accented and Japanese titles correctly in Notepad and Windows PowerShell.


## [0.27.2] - 2026-12-25

### Fixed
- **special-layout discs are now read to the end of their protection area.** A deep read gave the protection area (where SafeDisc keeps its sectors made unreadable on purpose) only 5 minutes. On Mafia CD 1 and both Battlefield 1942 discs that left about 9,400 of the area's 10,000 sectors unread, stored only as stand-ins, so those images were not exact copies of the discs. A deep read now waits up to 2 hours for the whole area, which a SafeDisc disc needs on a drive like the GT50N.
- Every readable sector at the edges of a skipped unreadable run is now read too. Runs vary by a sector or two, and the reader used to skip a little more than each run to be safe.
- A sector whose error-correction bytes differ from the standard ones is now kept exactly as read when the drive reports that it read those bytes cleanly. Some disc layouts use nonstandard sector patterns, and rebuilding them made the image differ from the disc.

### Added
- **Finish the protection area.** A disc saved before this version with an unfinished protection area says so on its page ("590 of 10,000 sectors read"). With the disc in the drive, the Finish the protection area button reads only the sectors that were never read and writes them into the saved image and its ISO, then checks redump.org again. Sectors the drive can't read stay stored the way redump.org stores them. Nothing else changes.
- PROTECTION_REPORT.md has a Protection area column and lists the discs that still need finishing.
- **Home movies from DVD recorders and camcorders.** Add a movie disc now also finds discs that were never finalized, where the recordings sit in `DVD_RTAV\VR_MOVIE.VRO` (DVD-VR) instead of `VIDEO_TS`. As with every home disc, the original files are kept byte for byte (with `VR_MANGR.IFO`), and an MP4 is made that plays anywhere.

## [0.27.1] - 2026-12-25

### Added
- **Each disc records its known signature markers.** Disc details name the marker and detection method, preserve the original byte stream, and explain when the original disc should be retained.
- **PROTECTION_REPORT.md.** Before each vault copy the app writes a table of every disc, its protection and how it was found into the library, so the vault carries it too.

## [0.27.0] - 2026-12-25

### Added
- **Vault: a proven off-site copy of the whole library.** A new Vault page copies everything in the library folder (discs, books, music, movies, records) to an external hard drive, a NAS share such as `\\nas\backups`, a mounted web disk, or a Dropbox / OneDrive folder. Every file is read back from the vault after it is written and must match its SHA-256 before it counts. Later copies only copy what is new or changed. The page lists each disk with its size and free space, says when one is too small, and refuses the library's own disk, because losing that disk would lose both copies. It shows progress while it works and says when the disk is safe to unplug.
- The vault never makes things worse. A disc image in the library that no longer matches the checksum taken when it was read (bit rot) never replaces the vault's good copy: the copy says so instead. A file that was changed keeps its older version under `_older\<date>`. A file deleted from the library stays in the vault.
- **Check the vault** reads every vault file again (due every 30 days; the Vault menu item shows a mark when it is due). **Restore test** copies a few files back, always including a disc image, and compares them.
- The vault carries its own `SHA256SUMS.txt` and a `README.txt` on how to restore, so it can be checked and restored without the app (`sha256sum -c SHA256SUMS.txt`).

### Changed
- **Settings > Updates is tidier.** Activation and update status sit together in one box (who the PC is activated for, then the key and last check underneath), and all the buttons are in one row below it: Check for updates, Check activation (was "Check now"), and Sign this PC out on its own at the right.

## [0.26.2] - 2026-12-25

### Fixed
- The staff portal now answers a problem report that is a little too big (over 512 KB) with a clear "too big" reply, instead of cutting the connection while the PC is still sending. This also let the 0.26.1 release build pass: 0.26.1 itself was never published, so 0.26.2 carries everything listed under 0.26.1 below.

## [0.26.1] - 2026-12-25 (not released)

### Changed
- **No more GitHub in the app.** The GitHub token box and the "send crash reports as GitHub issues" switch are gone from Settings.
- **Every helper program now comes from our own staff portal first.** Python, redumper, 7-Zip, FFmpeg, DOSBox Staging, cloudflared, chdman, ProtectionScan, par2, WinCDEmu, DirectX, cnc-ddraw and DXVK are kept on software.geneticrx.online, each pinned to one tested version. A new release somewhere else can no longer change what a PC installs. The outside site is used only if the portal has no copy or can't be reached, and every file is still checked exactly as before (SHA-256, GitHub's digest or the publisher's signature). The Windows installer gets Python and redumper the same way.

### Added
- **Friends see your whole library.** Every disc you have read is offered once its game is closed, also discs that are "Added" (not in redump.org) or "Saved with errors"; your friend sees that status next to it and can tick Verified only. Before, those were hidden, so a friend saw only one or two titles.
- **Friends' Libraries works like a file browser.** The roots are Games & discs, Movies & videos, Books & documents, Music and Other files, then your friend's own folders (book folders, an artist's albums). A drop-down picks the type; typing words searches inside the folder you are in. The results also fit a phone screen now.
- **Invite codes that never expire**, now the default (1 day to 1 year can still be picked). After making an invite you can change the friend's name, what they can see, how long the code works and whether they are trusted, give them a new code (the old one stops working) and revoke their access.
- **Problem reports go to the staff portal**, not GitHub. When a task fails or the app crashes, the end of its log and of the app log are sent with this PC's activation, at most once a day per problem; only portal admins can read them (Admin > Problem reports). Personal details are still removed first. Settings > The app has a switch to turn it off. The Report this problem button sends there too.
- **Friends can see and download your Audio Library.** Every album (Artist / Album) and every whole collection, like RAP US, is now in your shared library. A friend downloads it as one item, and it lands in their Audio Library under the same names. Both PCs need this version. A collection can be up to 512 GB (one disc stays capped at 10 GB).
- **Downloads page in the staff portal:** every kept version of our software (Windows installer, Linux packages, patches) with sizes, checksums and what changed, plus the helper programs with their licences and source code links.
## [0.26.0] - 2026-12-24

### Added
- **Activation for GeneticRX staff.** CD Archive Station now opens on an Activate screen until it is activated with a staff member's own key from the staff portal (software.geneticrx.online). A key works on up to 3 PCs. The app checks once a day that its activation still counts: a key or person that an admin turns off stops the PC at its next check. A PC that can't reach the portal keeps working for 7 days.
- **Updates come only from the staff portal**, and only to activated PCs. A copy that leaks outside the company gets no updates and can't be activated. Settings > Updates shows who the PC is activated for, with Check now and Sign this PC out.
- The staff portal itself (portal/ in this repository): an internal, not-for-sale site about our software, with invite-only staff sign in, downloads, activation keys and an admin section.

### Changed
- The GitHub token in Settings is now only for sending bug reports; updates no longer use it.

## [0.25.5] - 2026-12-24

### Fixed
- **Linux: the window no longer goes black while the graphics card is busy.** With a GPU miner (or a game) using nearly all of the card's memory, the app window showed large black areas or half-drawn, overlapping parts, worst when maximized or resized. The window now draws without the graphics card; the app's pages are light, so this costs nothing you can see. Only the app's own window is affected, never your normal browser.

## [0.25.4] - 2026-12-24

### Fixed
- **Buttons work for every game name.** The buttons in a game's panel (Rename, Mount & Play, Repair, Patch, Delete and the rest) carried the game's name inside a bit of code, so a name with an apostrophe, like "Pee-wee's", could stop the button from doing anything. They now carry the name as plain data.

### Added
- **DVD game images are compared with redump.org.** redump.org lists over 11,000 PC DVDs. A downloaded DVD image that matches one is marked as proven (bit-identical), like a CD; one that doesn't is marked "not in redump.org's list".

### Security
- The app's page now runs only its own script: the browser refuses any other code, even if some text from the internet ever slipped into the page. Pictures load only from the app itself and archive.org, and the page can only talk to the app.

## [0.25.3] - 2026-12-24

### Fixed
- **DVD game downloads now go into the Disc Library.** A downloaded DVD-ROM game image (bigger than a CD, up to a dual-layer DVD) was refused with "The image claims more than a CD can hold" after the whole download had finished. It is now filed exactly as downloaded, as an ISO with its checksums. A DVD image has no per-sector check like a CD, so the app says so instead of "every data sector checks out".
- **Easier to read in the light theme.** The gold buttons now have dark text instead of white, which was hard to read. Small green and orange labels (Verified, Repaired) are a shade darker so they are clear on their tinted backgrounds.
- Screen readers now get a name for every drop-down (Mount & Play, Logs, Downloads at once) and for the action columns in the Friends tables. Cover cards and the Home shelf no longer announce themselves as headings or list items.

### Security
- The app's own page tells the browser never to show it inside another site and never to pass its address on. The address holds the app's private key, so this keeps it to the app.
- The Logs view only opens logs inside the library, and the app refuses malformed requests cleanly.
- A picture link you paste for a cover can no longer be redirected by the site to a computer on your home network.

### Docs
- New project status page (docs/STATUS.md) and a permanent log of how each change was decided and tested (docs/EXECUTION_LOG.md). The roadmap now ticks items the app already does.

## [0.25.2] - 2026-12-24

### Changed
- **Disc Library: a slim Library health row instead of the big green block.** It's one line now: a coloured dot (green when all is well, orange when something needs a look), the result and the date it was checked. A shield button checks the library now, and a tools button opens a small menu with Re-check discs with errors, Make compact copies (CHD) and Add recovery files to older discs.
- The Disc Library's Add a downloaded game and Export list buttons are icon buttons with tooltips, so the top of the page stays on one line.
- The Book Library's New folder button is an icon button too. The Downloads page's Find more button now sits at the right edge like on every other page.

## [0.25.1] - 2026-12-24

### Fixed
- **The new icon shows everywhere after the update.** Windows keeps a cache of icons, so the desktop shortcut, Start menu and taskbar went on showing the old rainbow disc after updating to 0.25.0. Now, the first time a new version starts, the app tells Windows to draw its icons again.
- The app window's own icon (in its title bar and on the taskbar) is now the gold-arc logo too. It was still the old picture.

## [0.25.0] - 2026-12-24

### Changed
- **A new look, same name.** CD Archive Station has a calm, flat design with one brand colour, gold, used for the main button on each page, the selected menu item, progress bars and the logo. The purple gradients, the moving background, the grain and the glass blur are gone. Dark and light themes both use the same set of design tokens and pass contrast checks.
- **New logo and app icon:** a disc with a gold arc, the part that has been read and proven. It is on the Start menu, the taskbar, the installer and the window.
- **Covers first.** The Disc Library is now a grid of box art cards. Each card shows the cover, a short verdict on the cover (Verified, Repaired, Has errors and so on; the full verdict is the tooltip), the title, the number of discs and the size, and only the copies the game has. A game with no art shows a plain disc and "No cover yet". Cards open with a click, Enter or Space.
- Home has a new **On your shelf** row with the 10 newest finished games. Click a cover to open it.
- The Book Library shows two columns of books on wide screens.
- Empty libraries show what is missing and one button that fixes it (Find music, Find books, Open the Disc Reader).
- Buttons, badges and notices use line icons and words instead of emoji.

### Added
- **Phone and small-window layout** (820 px wide and less): a top bar with the menu button and the page name, a menu that slides in and closes on a choice, Escape or a tap outside, pages in one column, and bigger touch targets. Above 820 px nothing changes.
- Design docs in `docs/design/`: brand, design system, research and the test report.

## [0.24.0] - 2026-12-24

### Added
- **See every download connection live.** The Downloads page has a new Connections panel, like classic download managers: one row per connection with the archive.org server it is on, the file (and which piece of it, for big files), whether it is connecting, downloading, waiting for data, done, dropped or lost, its speed and a progress bar. The total speed and number of open connections show at the top. Next to it, a Connection log lists every connect, finish, drop and retry with the time.
- Big files (64 MB and up) already came in 16 MB pieces over up to 8 connections from every server that has them; now you can watch it happen. A piece that another server sent first shows as Dropped, and a server that fails shows as Lost with the reason.

## [0.23.3] - 2026-12-24

### Changed
- **Whole collections download about twice as fast.** archive.org sends one file at a time slowly, so a collection now fetches 4 songs at once, spread over the servers archive.org lists for the item. Tested on RAP US: 7 MB/s instead of 3.5 MB/s. A file that fails is tried again on the next server. The Downloads page says how many files are done ("1,204 of 10,984 files done").

## [0.23.2] - 2026-12-24

### Added
- **Sort search results by size.** Internet Archive Search's Order list has "Biggest first" and "Smallest first" (the size of the whole item).

### Fixed
- **A download no longer fails when archive.org stops answering for a moment.** "WinError 10060" (archive.org not answering in time) used to end the download. Now each file is tried again by itself, up to 7 times over about 9 minutes, and carries on from the byte where it stopped. If archive.org is down for longer, the Downloads page tries the whole download again by itself 3 times, 2 minutes apart. It skips every file already downloaded and checked, and the page says so. Pressing Try again later also carries on where it stopped.
- archive.org not answering is said in plain words instead of "<urlopen error [WinError 10060] ...>".

## [0.23.1] - 2026-12-24

### Changed
- The virus check at the end of a whole-collection download now goes folder by folder (one artist at a time) and the Downloads page shows how far it is ("Checking for viruses: folder 12 of 120 (2Pac)"), instead of one long scan of the whole collection with nothing moving.

## [0.23.0] - 2026-12-24

### Added
- **Audio Library.** Music downloaded with Internet Archive Search now has a library of its own, apart from the game discs' music. Every artist gets a folder and every album a folder inside it (audio/Artist/Album/), so songs of different artists never mix, and each song is named "01 - Title" so any music player lists them in order. The artist, album, song titles and track numbers come from archive.org's own details of the item.
- On Internet Archive Search, **Music and audio** now finds albums and songs (MP3, FLAC, Ogg), and the words you type match the artist as well as the title. An item shows "Music, to the Audio Library" with one Download for the whole album. Each song comes in the best format archive.org has (FLAC first, then the best MP3), is checked against archive.org's SHA-1 and for viruses like every other download, and goes through the download queue.
- The Audio Library page: artists, then their albums, then the songs. Play a song or a whole album right in the app, open a song in your PC's own music player, open the album's folder, see its archive.org page, or delete it. Search covers artists, albums and song titles.
- **A whole music collection in one click.** Some archive.org items are big collections already sorted into artist and album folders (such as "RAP US": 9,875 songs, 76 GB). For those, the item shows one Download that takes everything in it (songs, covers, booklets) into one Audio Library folder named after it, with its own folders kept inside. Nothing to pick. The Download button on a search result does the same. Names Windows can't use (such as "?" or a trailing space) are cleaned, and paths that are too long are shortened so every program can open them. A stopped download goes on where it stopped without checking finished songs again. Programs and zip files inside are virus checked one by one, then the PC's own scanner checks every folder of it. In the Audio Library, a collection opens folder by folder; play a song or a whole folder, open its folder, or delete it.

## [0.22.2] - 2026-12-24

### Fixed
- **Create movie MP4 no longer does nothing.** The Disc box now fills itself in (1 for a new movie, the next free number for a movie's other discs) and follows the title when you change it. The button always answers: it shows "Starting…", and if the movie can't start, the reason appears in a box under the button instead of the button staying silent. If the scan was lost, it tells you to press Scan the disc again.
- **A DVD layout that cannot be read through the standard path is identified quickly.** Pee-wee's Big Adventure exposed a layout the old spot-check could misclassify. The scan now samples 16 spots per video file and reports whether the standard filesystem path can provide a complete VOB. Unsupported layouts remain explicit errors. Tested on the physical disc: unsupported access is detected in 1.4 seconds.
- The Encoding device and Quality boxes in the movie form no longer cut their text off.

## [0.22.1] - 2026-12-24

### Added
- **Find box art looks further.** Besides Wikipedia it now shows the box art from the Steam and GOG store pages (their public search, no account needed), with the exact name first. A new **Search the web** button opens a picture search in your browser: copy a picture there and press Ctrl+V in the cover panel, or paste the picture's link into the new link box and press Use it.

### Fixed
- **Deleting an unfinished movie works again.** Files copied off a DVD kept the disc's read-only mark, and Windows refused to delete them ("[WinError 5] Access is denied" on VIDEO_TS.BUP). Every delete in the app now clears that mark first, and movie copies no longer take it over from the disc.
- **Find image finds box art for downloaded games again.** A game added from a download kept tags from its file name, such as "Dungeon Keeper (ISO)", and the Wikipedia search found nothing for that. Tags in brackets ((ISO), (USA), [!]) and Disc 1 / CD 2 are now taken off before searching, so Dungeon Keeper shows its box art.

## [0.22.0] - 2026-12-23

### Added
- **Book folders.** The Book Library has a New folder button and opens on your folders (BattleTech, Rule Books, and so on): click one to browse its books, and the back arrow returns to all folders. A drop-down on the Book Library and on Internet Archive Search (Save books into) picks the folder new book downloads go into; the choice is kept. Each book has a Move to another folder button, a search of your books looks in every folder, and an empty folder can be removed. On disk a folder is a real folder: books/<Folder>/<Book>. A friend's shared book lands in a folder of the same name.
- **Share books and music with friends.** Every book in the Book Library is now offered on Share My Library and in a friend's Friends' Libraries search (📚), the same as games and movies. A friend's download goes straight into their Book Library, with the PDF/EPUB, the cover and book.json, and says whose library it came from. The same book twice is refused. A disc whose music was saved as FLAC also offers that copy ("Music (FLAC)"), which lands in the friend's music folder for the same disc.

### Changed
- **Friends' Libraries search shows one row per game.** A game with several discs (Mafia, Battlefield 1942) was a row per disc, so it looked like several games. Now it is one row with how many discs, the total size and its weakest proof, and one download button queues every disc not already in Transfers. The ▸ arrow opens the discs, each with its own download button. The count under the table says "12 titles (18 discs) from 1 friend".

- **Settings in clear groups.** The Settings page puts its choices in four cards side by side: Library and drive, Reading discs, After a read, and The app, with one Save settings button under them. The drive report card, the virus check key and updates sit below in the same grid. On a narrow window the cards stack. Two long labels are shorter so their boxes line up.

### Fixed
- **Sharing stays on after the app restarts.** Pressing Start sharing is now remembered, so the app comes back sharing after it is closed and opened again, after an in-app update or after the PC restarts, until you press Stop sharing. A tunnel that drops (no internet for a while) doesn't forget it. The sharing settings (upload slots, direct transfers, the link notice board, the station name) and the invites were already kept.

## [0.21.3] - 2026-12-23

### Changed
- **A movie DVD in the Disc Reader goes to the Movie Library.** Reading a movie DVD (a VIDEO_TS folder and no setup program) on the Disc Reader page now says so and opens the Movie Library, which copies the movie files as they are, gets past damaged spots quickly and makes an MP4. The Disc Reader's sector-by-sector CD reading isn't made for DVDs: on a real movie DVD its fast pass was refused on every sector and the slow pass ran at 0.01 MB/s. Game DVDs that carry a VIDEO_TS folder for trailers still read in the Disc Reader.

## [0.21.2] - 2026-12-23

### Fixed
- **Download on a search result showed "[object Object]".** Adding a book or game to the download queue from the search results, or from an opened item, now shows what happened, for example "Technical Readout 3024: 1 file added to the download queue." The same fix covers every message from the Movie Library and Book Library, and a pop-up message can never show an object again.

## [0.21.1] - 2026-12-23

### Added
- **Stop a movie backup while the disc is being copied.** The Backing up card on the Movie Library page has a Stop button while the disc is copied. The half copy is removed, the same as a copy cut off half way, and the drive is free again. Once the disc is copied, the movie is made from the saved copy and finishes by itself, so the button goes away.

### Fixed
- **A movie disc with a long damaged area no longer takes hours of zeros.** Before, every unreadable sector was tried 3 times (about 0.6 seconds each), so a DVD whose 42.9 MB menu file could not be read at all spent about 3.5 hours writing zeros before it reached the movie. Now, after 32 bad sectors in a row, the copy jumps ahead in growing steps (up to 8 MB) until the disc reads again, like ddrescue. At the end of each file it comes back to every skipped area and reads in from both edges, so good sectors next to the damage are still saved. The middle of a long bad area stays zeros, and the count of unreadable sectors stays exact. Every skip is written to recovery.jsonl as range_skipped.
- **The movie is copied before the DVD menus.** The menu files (VIDEO_TS.VOB and VTS_nn_0.VOB) sit near the center of the disc, where damage is common, and the movie doesn't need them. They are now copied last, after the IFO and BUP files and the movie's own files.

## [0.21.0] - 2026-12-23

### Added
- **Home page.** The app now opens on Home: three big buttons for what people come to do (Read a disc, Find on archive.org, Play a game), how much is in each library (games with discs, proven discs and size; movies; books; downloads still to go; each one opens its page), everything running right now with its progress, and what was added most recently across the Disc, Movie and Book Libraries.
- **Status bar on every page.** A slim bar along the bottom shows the disc drive (and the disc in it), every task running (a disc read, a download with how many wait after it, a movie being made, a game being added, a PDF being made, an app update) with a small progress bar, and the free space on the library disk. Click any of them to go to its page. It never changes height, so nothing on the page moves. The light/dark switch moved here, so it is on every page.
- **Do other things while a disc reads.** A movie made from a file, a folder or another drive no longer waits for a disc read to finish (only a movie from the same disc drive does), and a disc read no longer waits for such a movie. Another game can be deleted while a disc reads (only the game being read can't). Settings can be saved while a disc reads; only the library folder and the drive wait until it has finished. Downloads already kept going.
- **Make a PDF from an EPUB.** A book that only has an EPUB gets a Make a PDF button in the Book Library. The app joins the EPUB's pages in reading order (each chapter on a new page, with its pictures and styles) and has the browser already on the PC (Edge on Windows; Chromium, Chrome or Edge on Linux) print it to a PDF, with no window, no internet and no scripts (anything that could run or fetch from the web is taken out first). The PDF is added to the book, so Read opens it right in the app. Nothing extra to install on Windows.
- **Better search results in Internet Archive Search.**
  - Page numbers (first, last and the pages around the one you're on) above and below the results, instead of only Previous and Next.
  - Results per page: 25, 50 or 100 (remembered).
  - Order: most downloaded, A to Z, newest first or oldest first (archive.org sorts the whole search, not just the page).
  - Group: by kind (technical readouts, rule books, sourcebooks, scenarios and maps, novels and stories, magazines, manuals and guides, demos and shareware, collections), or by decade.
  - Copies of the same title are put together (for example "Quake II" and "QUAKE 2 [ISO]"): one row, the most downloaded copy first, with "N more copies" to show the others.
  - Each result has icon buttons: Preview (books), Download, and Open. Download puts the item straight into the download queue (every disc of a game, or the book or video), skipping what you already have; an item with more than 8 files opens so you can pick. A result you already have shows a tick that goes to its library.
  - Book results show their cover, and an opened book shows its cover with a Preview button at the top; Download is in the preview, so you can look first and download if it is the right one.
  - Opening an item from far down the results scrolls up to it.

### Changed
- The in-page "Downloading" box on Internet Archive Search is gone: the status bar and the Downloads page show the download, and a message pops up when it ends. The results no longer jump down when a download starts.

### Tested
- Tests: a movie from a file isn't held up by a read, one from the disc drive is, and a read waits only for a movie from the disc drive (Windows drive letters and Linux /dev/sr0 or where it is mounted); another game can be deleted during a read, the one being read can't; settings save during a read, the library folder and drive refuse; Home counts every library and lists the newest first; EPUB pages are joined in reading order each on a new page; nothing that runs or reaches the internet is left; pictures and styles point at the unpacked files; a file name pointing outside the EPUB is refused; a damaged EPUB says so; the browser runs with no network and only a real PDF is kept; a browser is found on Linux; the PDF is added to the book and becomes what Read opens; Download on a result queues every disc not already had, refuses when everything is had, and an item with many files must be opened; rows per page and order reach archive.org, and bad values fall back. A real Chromium run turned a two-chapter test EPUB into a two-page PDF in 0.5 seconds. Screenshots at 1024, 1280 and 1600 wide, idle and with a read, a download and a movie running: no boxes overlap, the status bar and menu fit.

## [0.20.0] - 2026-12-23

### Added
- **Download queue and a Downloads page.** Press Download on as many discs, books and videos as you like in Internet Archive Search: the first starts at once and the rest wait their turn (it used to refuse with "A download from archive.org is already running"). The new **Downloads** page (in the menu under Add, with a count of what is still to go) shows the download running now with its progress bar and Stop, the ones waiting in order (move them up or down, or take them off), and the finished ones (Open goes to the library that holds it; a stopped or failed one has Carry on or Try again). The list is kept when the app closes or updates: a download that was running carries on first, from where it stopped. A failed download doesn't hold up the rest. Downloads keep going while a disc reads.
- **Results say what you already have.** Search results and an item's files are marked "In your Disc Library", "In your Book Library" or "In your Movie Library" when you already downloaded them (and "In the download queue" while they wait), and the Download button becomes a button that goes to that library. A new "Hide what I already have" box hides them from the results (the choice is remembered).
- **Left-out results can be shown.** Items that can only be borrowed on archive.org, and items offering cracks or key generators, are still left out, but the results now say how many and a "Show left-out items" box shows them, dimmed and marked with the reason. They can't be opened or downloaded (asking for one by name is refused too).
- **Preview a book before you download it.** Books in the results and in an item have a Preview button that opens archive.org's own book reader in a pop-up, so you can page through it first. Download (or Choose what to download) is right there in the pop-up; Esc or the close button shuts it.

### Changed
- **A wider, tidier menu.** The menu is wider so every name fits on one line (Internet Archive Search used to wrap), with a thin line between the groups and the app name on one line.

### Tested
- Tests: downloads run one at a time in the order they were added; the same file can't wait twice (but can again once finished); the queue survives a restart and the interrupted download goes first; a damaged queue file starts an empty queue; waiting downloads can be moved and taken off, a running one can't be taken off; stopped or failed downloads can be tried again; Clear finished keeps the rest; only the newest 30 finished are kept; the file is written whole; through the app, a second Download waits and both land in the Disc Library, a stopped download is marked stopped and the next still runs, a failed one doesn't stop the queue; results and an item's files say what is already in the library; left-out results come back marked with the reason; an item offering cracks is refused even by name. Screenshots at 1024, 1280 and 1600 wide: no boxes overlap, every menu name fits on one line, the preview opens and closes.

## [0.19.0] - 2026-12-23

### Added
- **Big downloads come in parallel pieces from every server that has the file.** archive.org keeps each item on two or three servers (two in the US and one in Canada), and one stream from one of them runs at about 13 to 15 MB/s. Now any file of 64 MB or more is fetched in 16 MB pieces over up to 8 connections at once (never more than 4 to one server), each taking the next piece from whichever server is free. Measured from the Fedora PC on the 760 MB Quake 2 disc: one stream 5.9 MB/s, 4 connections 13.8 MB/s, 8 connections 22.4 MB/s; the whole disc came down in 39 seconds, SHA-1 checked. A server that fails or sends the wrong bytes is tried less and then dropped, and its piece goes to another server. Servers differ a lot: measured from the Fedora PC on the Quake 2 disc, one ran at 19.5 MB/s, one at 8 MB/s and one at 0.5 MB/s. A server running at under a quarter of the fastest one's speed gets no new pieces, and at the end a piece still coming from a slow server is fetched again from a free fast one (whichever copy finishes first is kept), so one slow server can't hold up the whole download. A piece only counts when the server says exactly which bytes it sent and sends all of them. This covers disc images, books and videos from Internet Archive Search, and disc images that Repair fetches from archive.org (those are now checked against archive.org's SHA-1 too). Only archive.org's own servers are used, never torrents.
- A stopped or cut-off big download keeps the pieces it has (listed in a small .part.json next to the file), and the next press of Download fetches only the missing ones. A half-finished download from an older version counts for the pieces it already holds. If no server will send pieces, the app falls back to one stream as before. Files inside a ZIP on archive.org (read through its ZIP view) still come in one stream.

### Changed
- **Books, documents and PDFs.** The Books choice in Internet Archive Search is now called "Books, documents and PDFs". It also finds documents and manuals: words are matched in the title, subject or description, and every kind of PDF that archive.org keeps (scanned "Image Container" PDFs and the searchable "Additional Text" copies too) counts. A searchable copy is shown with its book, not as a second book.

### Tested
- Tests: the Books, documents and PDFs query and label; every PDF kind counts; pieces come from every server and join up byte for byte; a server that is down or fails every other time is worked around; short pieces and pieces with the wrong byte range are never kept; when every server is down the pieces are kept for later; servers that only send whole files mean one stream; Stop keeps the pieces and the next try fetches only the rest; an old single-stream part file is kept; a wrong SHA-1 deletes the download; progress only goes up and ends at the size; a very slow server can't hold up the download; no more connections than allowed; only *.archive.org servers from the item's metadata are used; Internet Archive Search and Repair use the pieces for big files; a file inside a ZIP stays one stream.

## [0.18.0] - 2026-12-23

### Added
- **Book Library, and Internet Archive Search for books and videos.** Internet Archive Search now has Books in the Content list. Type a topic or title words, such as dogs or cats, and it finds books on archive.org whose title or subject matches and that have a PDF or EPUB anyone may download. Open an item to see its books (each one as PDF + EPUB when both exist), and press Download. The book comes from archive.org with the same SHA-1 check, resume and virus check as a disc, and goes into the new **Book Library** page with its cover, author, year and topics. There you can search your books, read a PDF right in the app (in a new window), open an EPUB in your PC's e-book reader (browsers can't show EPUB), open the folder or the archive.org page, or delete a book. A book that is already in the library shows "In your Book Library" instead of Download.
- **Videos go into the Movie Library.** Searching Movies and video now also finds items with MP4 videos. An MP4 downloads into the Movie Library as its own disc (with a hash list), ready to play there. Disc images found the same way still go into the Disc Library. The operating system list is hidden for books, movies and music, where it means nothing.

### Changed
- **The menu is grouped by what you do, with plainer names.** Add: Disc Reader (was Station), Internet Archive Search (was Internet Archive). My libraries: Disc Library (was Library), Movie Library (was Movies), Book Library (new). Play: Mount & Play. Friends: Friends' Libraries (was Network), Share My Library (was Sharing). More: Settings, Logs. Each page heading matches its menu name, and messages that named a page use the new names. Disc Reader is still the page the app opens on. (A to Z was tried first; grouping by task puts the pages people use most at the top and the setup pages at the bottom.)
- **Every library can delete what it holds.** The Movie Library now has a Delete button on each disc (the MP4 and the disc's original files), and on each "Not finished" disc (its saved original). Deleting a movie's last disc removes the movie and its cover. Nothing is deleted while a movie is being made. Deleting every copy of a game disc in the Disc Library now removes that disc's FLAC music copy too (it was left behind). Books can be deleted in the Book Library; games, discs, patches and covers already could.

### Security
- A book's PDF is served to the app window only after the app checks it starts like a real PDF, with "nosniff" so the browser never treats it as a web page, and only from inside the book's own folder. EPUBs are never shown inside the app: they open in the PC's own reader.

### Tested
- Tests: the Books query searches title and subject, asks only for PDF/EPUB and ignores the operating system; the Movies query finds disc images and MP4s; an item's books are grouped one PDF and one EPUB per book (the original first) and its videos one MP4 each; a book is filed with its record (author, formats, SHA-256) and cover, and listed with what can be read; the same book twice is refused, and another book with the same title gets its own folder; a fake PDF is not offered for reading; book files can't be reached outside their folder; a book with a virus is not added; an MP4 lands in the Movie Library as a disc and the same disc number twice is refused; open and delete only touch books; a movie disc, an unfinished disc and a whole movie can be deleted (the last disc takes the movie and its cover), bad names and missing discs are refused, and nothing is deleted while a movie is being made; deleting every copy of a disc removes its music copy, deleting one copy doesn't; every library page has a delete button.

## [0.17.0] - 2026-12-23

### Added
- **Internet Archive page: find disc images on archive.org and add one to the library.** A new "Internet Archive" page has two lists: Content (Games, Applications, Operating systems, Movies and video, Music and audio) and Operating system (Any, Windows, MS-DOS, Linux, Mac, Other). There is also an optional box for title words. Search shows the items that hold a CD or DVD image (an ISO, or a CUE sheet with its BIN files), most downloaded first, 50 to a page, with year, size, downloads and license. "Discs" lists the images in an item (Ultimate Quake shows its three discs). You can set the title and disc number, then press Download. The disc comes straight from archive.org over HTTPS with a progress bar and a Stop button, and a stopped download carries on where it stopped. Each file must match the SHA-1 that archive.org lists for it. Then the virus check runs (VirusTotal by fingerprint and the PC's virus scanner), and the image goes into the library the same way as "Add a downloaded game": it is compared with redump.org and gets its own hash list, ready for Mount & Play. A file with a virus is deleted. A file that could not be checked (no VirusTotal key and no scanner) stays in downloads, and the next press of Download carries on from there without downloading it again.
- Left out on purpose: items that archive.org only lends while logged in (they can't be downloaded), titles offering cracks, key generators or warez, torrents, and anything over 10 GB (bigger than any one disc). Search words can only search titles: field names and brackets typed into the box are dropped.

### Tested
- Tests: the queries for each content type and operating system; search words can't add fields; unknown choices are refused; results are read, and lending-only items and cracks are left out and counted; an item's ISO and CUE+BIN discs are grouped (including multi-track BINs and disc numbers) and a lending-only item is refused; download checks the SHA-1, deletes a wrong file, resumes a cut-off file with HTTP Range, skips a finished file, reports progress, checks free space first, refuses names that would leave the download folder or are torrents, keeps a file's folder inside the item, and stops on Stop keeping the part; the page API files a clean download into the library and removes the download folder, deletes a file with a virus, keeps a file that could not be checked, takes the file list from archive.org rather than the page, and only opens archive.org item pages.
- Live against archive.org from the Fedora PC: all six content types return results in 1 to 2 seconds (5,203 Windows games); Ultimate Quake (Europe) lists Quake2.cue+bin, Quake3.iso and Winquake.cue+bin; a 14 MB DOS game ISO (Epic Pinball) downloaded in 10 seconds with its SHA-1 matching; half of it cut off and carried on in 4 seconds; a third press downloaded nothing. The page was checked in Chromium: no page errors, no boxes overlapping.

## [0.16.17] - 2026-12-23

### Added
- **Movies: "Make the movie again" from the saved original, with no disc needed.** When making the MP4 fails (for example the disk filled up or FFmpeg stopped), the copy of the disc was already kept, but the app gave no way to use it: the disc vanished from the list, and the only way to try again was to put the disc back in. Now the Movies page has a "Not finished" box listing each such disc with the reason the last try failed and a "Make the movie again" button. It makes the MP4 from the saved original with the same choices as the first try (titles, quality, format, unreadable-sector count) and only reads the original. If it fails again, the original and the reason stay. Discs that failed on an older version can be retried too: the app scans the saved copy and picks the main video again, and counts the unreadable sectors from the copy's recovery log.

### Fixed
- **A second try can no longer replace or delete a saved original.** Before, reading the same movie disc again with the same disc number copied it over the saved original. If that second try failed before the copy finished, the app deleted the whole disc folder, including the original from the first try. Now a disc number with a saved original waiting is refused, with a pointer to "Make the movie again". The only exception is a copy that was cut off half way (the PC stopped), which is no archive: that one is shown as cut off, and the disc can be read again. Picking a folder inside the movie library as a new source is refused too.

### Tested
- Tests: a failed MP4 writes what the next try needs; the disc is listed as not finished and not as a movie; the retry makes the MP4 and movie.json, keeps the original byte for byte, keeps the first try's quality and unreadable count, and its hash list covers the original and the MP4; quality can be changed; a second failure and a missing FFmpeg keep the original; a disc that failed on an older version is retried; a finished disc and a disc with no original are refused; a new read never replaces a waiting original; a copy cut off half way can be read again; a folder inside the library is refused as a source; the Movies page API lists the disc and runs the retry in the background; a path outside the library is refused.

## [0.16.16] - 2026-12-23

### Fixed
- **A finished deep read no longer stays open when the drive stops answering at the end.** Games Disk v1 disc 2 was saved at 11:59 PM (3,019 sectors unreadable, 6,235 repaired), and then the read sat for over half an hour without ending. The app had asked the drive to open the tray, and the drive no longer answered. The deep read used a plain driver call with no time limit for this, unlike the "Eject" button, which gives up after 60 seconds. Now the deep read gives up after 60 seconds too. It notes in the session log that the drive is not answering, and the progress line says "Saved. The drive stopped answering when asked to open the tray: unplug it for a few seconds". Windows can keep a program alive while one of its driver calls hangs, so the window no longer waits for such a read to end: 30 seconds after the read has printed its result and said the tray is stuck, the window shows the task as finished (the disc is saved), and other tasks and updates can run again. Unplugging the drive for a few seconds frees it.

### Tested
- Tests: a drive whose tray call never returns ends the deep read within the time limit, with the log line, the "EJECT FAILED" line and the progress message; a working tray still opens and is logged; the deep read no longer calls the drive's eject directly; the window shows a saved read with a stuck tray as finished (exit 0, its result kept, not running) while a normal read still waits for its program to end.

## [0.16.15] - 2026-12-23

### Added
- **Drive report card: read speed history.** The card in Settings now says how fast this drive has been reading. It uses what every deep read already keeps (the first pass over the disc and its time), so discs saved before this version count too and nothing new is stored. Only clean discs count for the speed, because a scratched disc reads slowly in any drive. With 4 or more clean discs the card says the speed is steady, or warns when the newest clean discs read well below the drive's own earlier speed (clean the lens, let it cool, try another USB port or cable). If the drive stopped answering during one of the last 5 reads, the card names those discs. The last line sums up the latest read: first pass, weak sectors, the whole read's time and what is still unreadable.

### Tested
- Tests: the first-pass speed of a clean read; weak sectors, unreadable sectors and hangs make a read not clean; a read without a log falls back to its whole time; steady speed, a slowing drive, a slow damaged disc that must not count, too few clean reads, recent hangs, the last read, no reads at all; the scan keeps only this drive's discs; the Settings card shows the lines. Dry run with the real numbers of 8 discs read on the GT50N: "steady, about 1.4 MB/s (10x)", Blue Shift disc 1 named for the drive hangs, and Games Disk v1 disc 1 as the last read (50,465 sectors still unreadable).

## [0.16.14] - 2026-12-22

### Added
- **Export list shows what each disc became and which discs are missing.** Each disc now has a "Copies" column in plain words: disc image, repaired copy, patched copy, files taken out, music as FLAC. "Repaired copy" is now per disc (before, every disc of a game said "yes" when any one disc had a repaired copy). A set with discs not yet saved gets a row for each missing disc: "Not saved yet" while the set is open, "Not saved: the set was closed without it" once it is closed, so a printout shows the gaps.

### Tested
- Tests: copies per disc in plain words, repaired copy per disc, a row for a missing disc in a closed set and in an open set, the report shows the new column and rows, the disc count still counts only saved discs, and the app reads the copies from the library folders (original, fixed, patched, files, music). Checked the report in a real browser: no page errors, columns fit at 1100 px.

## [0.16.13] - 2026-12-22

### Added
- **Library: Export list.** A new "Export list" button next to "Add a downloaded game" writes two files into the library folder and opens the first: LIBRARY_REPORT.html, a printable page with one table per game (each disc's status, label, kind, date, size, unreadable sectors, redump.org name, repaired copy and SHA-256), and LIBRARY_LIST.csv, one row per disc for a spreadsheet. A game with no disc saved yet is listed too. The summary at the top counts games, discs, total size, discs that need attention and sets with missing discs. Cells that start with = + - or @ get a leading apostrophe so a spreadsheet never runs them as formulas. Both files are written to a temporary name first and then swapped in, so a half-written list never replaces a good one.
- **Drive report card: USB selective suspend.** On Windows, a drive on USB can be powered down by Windows between reads ("USB selective suspend"), which can stall a long read or make the drive vanish mid-read. The drive card now shows how the drive is connected (USB, SATA and so on). For a USB drive it says whether USB selective suspend is on, and if it is, offers one button, "Turn off USB selective suspend", which turns it off in the current power plan (plugged in and on battery). Nothing changes until you press it.

### Tested
- Tests: 8 for the export (rows per disc, a game with no disc, plain status words, the formula guard, HTML escaping and counts, the endpoint writes and opens the report, the token check) and 12 for USB suspend (reading powercfg's output, the exact commands, a refusal, the bus type from the Windows storage descriptor and from Linux sysfs, the card lines, the endpoint). Checked in a real browser: the Export list button does not touch its neighbours at 1280, 900 and 700 px wide; the drive card shows the warning and button, and after a click shows "off". On the real Windows PC: the GT50N drive reports bus "usb", USB selective suspend is on there, and powercfg accepts the change without admin rights (tested by writing back the current value, so nothing changed).
## [0.16.12] - 2026-12-22

### Fixed
- **The music check finds the read offset from the CUETools database too.** For a disc AccurateRip doesn't know, the music check looked the tracks up in the CUETools database (CTDB) but compared them only at the offset the files were saved with. A few samples off is enough to miss every track, so discs with correct music showed "0/10 match". Now the check slides each of up to three tracks across the offsets CUETools tries (about ±2,900 samples) and uses the offset where they match, as it already did with AccurateRip. On this station's library: Malkari's music (already proven by redump.org) matches CTDB 12 samples from how redump.org aligns it, and Gunlok disc 2's track 3 matches 4 samples from the drive's listed offset. A fresh read that redump.org doesn't know is corrected by the offset CTDB proves before the drive's listed offset is tried.
- **Another edition's CTDB entry no longer reads as a mismatch.** CTDB answers with similar discs too. For Half-Life disc 1 its only entry is another edition (same music track lengths, a bigger data track), and the check said "0/27 match", as if the music were damaged. Now such an entry still proves a track when it matches, but a miss shows as "not listed", and the summary says only another edition is listed.
- **The first and last music tracks are checked against CTDB correctly.** CTDB gives its stride in samples (5880 = 10 sectors), and the check read it as 16-bit words, so it left out half as much at the start of the first track and too little at the end of the last one: those two tracks could never match. Measured on Malkari, whose music redump.org proves: CTDB leaves out 5,880 samples at the start and 7,644 at the end.
- **CTDB "not found" reads as not listed.** CTDB answers 404 for a disc it doesn't have; the check showed "could not ask (HTTP Error 404)".

- **0.16.11 was not published on its own.** Its release build stopped on a test that checked the owner's "sent" count a moment before the server recorded the last range (the guest had already read every byte). The test now waits for the count; the app was right. 0.16.12 carries everything in 0.16.11.

### Tested
- Tests: a rolling CRC matches zlib's CRC at every sample; an old read 102 samples off and a fresh read 30 samples early are found and matched through CTDB alone (the fresh read is corrected by CTDB's offset, not the drive's); another edition's entry gives "not listed", and still proves tracks that match; an entry for this disc still reports a damaged track as no match; a 404 means not listed; the start and end CTDB leaves out match what Malkari's real entry needs. Checked on the real Malkari, Gunlok disc 2 and Half-Life disc 1 images on DigiDesktop.

## [0.16.11] - 2026-12-22

### Changed
- **Library search finds more.** The search box looked at a game's title and folder name only. It now also matches each disc's volume label, kind, imaging date and redump.org name, the status shown on the badges (verified, files verified, errors, repaired) and closed / in progress. Every word you type must match, so "2026-12 errors" lists the discs saved with errors this month and "mw3" finds MechWarrior 3 by its disc label. When nothing matches, the Library says so instead of "Nothing archived yet".
- **Written CD-Rs read faster.** On a CD-R written in packets (Forsaken disc 1) the link blocks between packets can never be read, and every failed try costs the drive about 11 seconds. The first pass already tried such a sector 2 times; the second pass now tries it once more instead of 2 more times. A sector that only reads late is still recovered.

### Tested
- Tests: a link block on a packet track gets 3 tries in all (2 + 1), a pressed track keeps every try, and a sector that reads only in the second pass is still recovered. Checked in a real browser with three games: searches by title, label, status, date, several words, and a search with no match.

## [0.16.10] - 2026-12-22

### Fixed
- **Repair takes only this game's disc image from an archive.org item that holds many games.** Some Internet Archive items are collections of many games' CDs (for example a set of Linux game CDs). Repair used to fetch the first three disc images in such an item, whatever games they held: hundreds of MB of the wrong games, and the right one often never reached. Now repair ranks the images by how well their names match the game (its title, the titles it searched for, and the damaged file's own name) and by the folders they sit in. Short names count: "Linux CivCTP 1.0" and CIVCTP.TAR find "[Linux] Civilization Call to Power/Civilization Call to Power.iso", because CIVCTP is made of the starts of CIVilization Call To Power. In an item with more images than repair fetches, only matching images are fetched. If none match, repair skips them and says so. Items with one or two images work as before, best match first.


### Added
- **Delete a whole game from the Library, with or without discs.** The game page has a new trash button next to Rename. Before, only a disc could be deleted (from its disc box), so a game with no disc left, such as a disc set that was started and never read, stayed in the Library for good. Deleting a game asks first, then removes every copy of its discs (original, fixed, patched, files), the installed game, patches, FLAC music, cover and its inventory rows, and ends a disc set that was waiting for it. It can be deleted while a task runs on another game; a task on this game, or one that checks the whole library, has to finish first.
- **Check a saved disc against the disc, without reading it again.** A disc saved with standard reads whose mount test failed or could not run (Forsaken disc 1, before 0.16.9) shows **Check against the disc**. Put the disc in and press Start: only the mount test runs (about a minute instead of an hour's read), the library row gets the new mount test line, and the disc gets the status a full read would give (Forsaken: Files verified). It refuses a different disc in the drive (volume label and serial are checked first), and the saved image is not changed.

### Tested
- Tests: only the matching image is fetched from a six-game collection, also when only the damaged file's name matches; a collection with no match fetches nothing and says why; words like "linux", "game" and "disc" don't count as a match; a short name finds its game in a ten-game Linux collection and needs three words; loose files of the right name and size still come before whole images; the repair job passes its titles through. Deleting a game with discs removes it everywhere and leaves other games alone; a game with no disc is removed and its disc set ends; bad names are refused; the endpoint refuses while a task works on that game. Check against the disc: a passed mount test makes Forsaken Files verified and replaces the old mount test line; a failed one keeps the status and records why; another disc, the same label with another serial, an empty drive and deep reads are refused before any test. Checked in a real browser: the Check against the disc button shows for a Forsaken-like row and opens its form; the trash button sits between Rename and Close with its tooltip, asks first, deletes and reloads the Library. Full suite: 808 passed, 1 skipped (before the short-name change; the repair tests pass after it).

## [0.16.9] - 2026-12-22

### Fixed
- **The mount test works on images Windows can't read.** Windows mounts some images without being able to read their files: Forsaken disc 1 (a CD-R written in packets, whose file list is spread over two data tracks) mounted as a drive with no file system, and the mount test stopped with "A parameter cannot be found that matches parameter name 'File'". Without a mount test such a disc can never be **Files verified**. Now, when Windows can't read the mounted image, the app reads the image's file list itself (2,440 files on Forsaken) and compares names and sizes with the disc; if only the way names are written differs, it compares the sizes. The result says which way was used. Forsaken disc 1 gets the new check the next time it is read.

### Tested
- Tests: an image Windows can't read is compared through the app's own file list; a missing file still fails; names written differently fall back to sizes; normal Windows results and other errors are unchanged. Checked on DigiDesktop: Windows mounts Forsaken's image with no file system, and the app's reader lists its 2,440 files.

## [0.16.8] - 2026-12-22

### Fixed
- **The original app icon is back.** Version 0.11.2 replaced the app icon (the rainbow disc with the green check) with a small 32-pixel picture of a disc drive that Windows had to blow up for the desktop shortcut, so it looked blurry. The original icon, which has every size Windows asks for up to 256 pixels, is back for the desktop shortcut, Start menu, taskbar, the tray and the Linux app menu.

### Tested
- Tests: the icon has the 16, 24, 32, 48 and 256 pixel sizes and is the original picture.

## [0.16.7] - 2026-12-22

### Fixed
- **A read no longer freezes after the drive stops answering.** Reading Blue Shift disc 1, the USB drive stopped answering at the start of the second tries on a 5,718-sector band at the disc's outer edge. The app noticed, stopped the second tries and saved everything it had read, but then waited forever for Windows to close the drive: a drive command that never finished keeps the drive busy until the drive is unplugged. The Station page showed "starting repair rounds" for half an hour while nothing happened. A drive that stopped answering is now let go in the background, so the read goes on to save its result, report and library row.
- **The Station page says when the drive stopped answering.** It says "The drive stopped answering: second tries stopped, saving what was read. Unplug the drive and plug it back in before the next disc", in a full read and in "Read damaged parts again". Before, this was only in the read report.
- **The update button works again, and says so when an update fails.** On DigiDesktop four in-app updates to 0.16.6 failed with Windows Installer error 1310 on bugreport.py and were rolled back, and the app reopened on 0.16.4 without a word. The cause: files that an install with administrator rights had created belonged to Administrators, and the update button installs without those rights, so it could not replace them. Now an install that fails this way is tried once more through Windows' permission prompt, and when the app reopens after a failed update the top bar says "The update to X did not install", with Windows' own reason and a **Try again** button. A cancelled permission prompt is named as a cancel.

### Improved
- **Deep reads can be Files verified.** A deep read whose unreadable sectors all lie outside every file and folder, whose mount test matched every file and whose music is proven now ends **Files verified**, like a standard read, instead of "Saved with errors". Blue Shift disc 1 is one: its 5,718 unreadable sectors lie past the end of the CD's file system. Press "Re-check discs with errors" in the Library to update discs saved before 0.16.7.

### Tested
- Tests: closing a drive that hung returns at once and the handle is closed once the drive is unplugged; a healthy drive closes as before; the Station page names the hang.
- Tests: the update script records Windows Installer's result, retries a 1603 failure once with the permission prompt (paths with quotes included) and restarts the app; a failed, cancelled or "successful but unchanged" update is shown once after the reopen with the reason from the installer's log.
- Tests: Blue Shift disc 1 becomes Files verified; a file hit, a failed mount test, unproven music, a mismatch or unread protection keep "Saved with errors".

## [0.16.6] - 2026-12-22

### Improved
- **Discs saved before 0.16.5 get the new status without reading them again.** A disc saved with standard reads that ended "Saved with errors" although no file or folder lies on an unreadable sector, its mount test passed and both read passes agree, is now marked **Files verified**, like a new read would be. The saved read result and the mount test line in the library row are enough; the disc is not needed. This happens at the end of the next disc job or library check, is written to SESSION_LOG.md, and the row's notes say it was rechecked. Discs with music are left as they are, because the proof of their music wasn't saved. On DigiDesktop this applies to Forsaken disc 1.

### Tested
- Tests: Forsaken disc 1 becomes Files verified once and only once; it stays when the mount test didn't pass, when a file is hit, when the disc has music, for deep reads and for discs already verified.

## [0.16.5] - 2026-12-22

### Improved
- **A CD-R written in packets is no longer called damaged.** Forsaken disc 1 is a CD-R written with packet writing (like Adaptec DirectCD: a UDF disc whose second data track was recorded bit by bit, as its table of contents says). Between the packets such a disc has short link blocks (up to 7 sectors) that no drive can read and that hold no data. The read found 34 of them, none inside a file, yet the disc was marked "Saved with errors" and its cause would have been guessed as "small damaged spots". Now unreadable runs of up to 7 sectors on a disc recorded this way, when no file or folder lies on them, are named **How the disc was written** in the Library (📝, not a warning) instead of disc damage, are never offered as a problem report, and are no longer a reason to read the disc again with another drive. Longer runs, or any run that touches a file, are still judged as damage.
- **Reading a CD-R written in packets is much faster.** Each try at a link block costs the drive about 11 seconds and never succeeds, and every failing sector was tried 6 times in each of the 2 passes: Forsaken's 34 link blocks made a 200 MB read take 61 minutes. On a track recorded in packets a failing sector is now tried twice per pass (4 times in all), which cuts that to roughly 25 minutes; the Station page says why. Pressed discs keep all 6 tries.
- **Discs read with standard reads can be Files verified.** A standard read (used when the drive can't do raw reads, or the disc has several data tracks) could only end Verified or Saved with errors. Like the deep read, it now ends **Files verified** when some sectors are unreadable but none of them belong to a file or folder, the mount test matched every file with the disc, both read passes agree, and any music on the disc is proven.
- **The Library explains standard reads too.** It read only the deep read's result file, so a disc read with standard reads (Forsaken, for one) showed no verdict and no cause in the Library. It now reads their result too, and a standard read saves its status and mount test result with it.

### Tested
- Tests: a track recorded in packets tries a failing sector 2 times per pass and a pressed track 6; a sector that fails every try of the first pass is still recovered in the second.
- Tests from the real Forsaken read: its 34 sectors are link blocks; the same sectors on a disc recorded in one go are still damage; a link block inside a file is still damage; a long run on a packet disc is still damage; the status needs every condition (files, mount test, both passes, music); and the Library reads a standard read's result.

## [0.16.4] - 2026-12-21

### Improved
- **You can see a repair working.** While Repair runs, the Station page shows a real progress bar: each source it tries is numbered ("Source 2 of 5"), and every download counts its MB ("downloaded 120 of 300 MB"). The search of the Internet Archive counts its titles too ("2 of 4").
- **Every disc shows its last repair in the Library**, also when nothing could be repaired: when it ran, how many files it repaired, which are still damaged, how many sources it tried and how many copies it refused (virus check or a different version). Point at the line to see each file and where its bytes came from. Before, a repair that found nothing left no trace.

- **Every disc with read errors says what caused them: the disc or the app.** The Library and READ_REPORT.md now name the cause from the pattern of the unreadable sectors: a scratch or chip (damage repeating once per disc turn, or many small spots in one ring), a missing or damaged reflective layer (thousands of sectors in a row the laser can't see, flagged "at the outer edge" when it lies past sector 300,000, where rot starts; MechWarrior 3 has 21,692 in a row; sectors that were never retried because the read was finished early are named, so you read again before giving up on a disc), pinholes or rot spread over the disc, or a few dust spots. Sectors reserved by a disc layout are not counted as damage, and the last sectors of the disc (run-out) are ignored. Disc damage can't be fixed by the app, so it is never sent as a problem report; unsupported disc layouts and app crashes are ("Worth a report").
- **Problems can be reported to the developers as GitHub issues.** After a task fails because of something the developers can fix, the Station page shows **📨 Report this problem**. It first shows exactly what will be sent (the issues are public); then, with a GitHub token in Settings that may write issues, the app files it under that account (or adds a comment to the issue already open for the same problem), and without one GitHub's new-issue page opens filled in for you to submit. Crashes of the app itself can be sent on their own: off until you switch on "Send crash reports to the developers on their own" in Settings. Before anything leaves the PC the report is cleaned: the options you typed (links, notes, folders) are left out, links keep only their site name, folders keep only the file name, and user and PC names, e-mail and IP addresses, friend codes, keys, tokens and encrypted data are removed. The same problem gets the same fingerprint on every PC; each PC reports it at most once a day.

### Fixed
- **Repair no longer calls a file proven when the disc gave none of its bytes.** On MechWarrior 3 (21,836 unreadable sectors), 16 small files were entirely unreadable, so "equals every byte the disc read" was true of any file of the right size: one icon was filled from an icon of the same size inside another program. Now a file the disc gave none of the bytes of is only taken from a file of the **same name**, FIXES.md has a Proof column ("bytes", or "name and size, same source proved \\DATA1.CAB" when the same download proved another file byte for byte, or "name and size" alone), and a disc whose repair has any "name and size" only file is not marked Repaired. A file of another name also needs real evidence: at least 64 KB (or a tenth of a small file) of bytes the disc proved, and "same source" means the same disc image, archive or folder. A later, more careful repair also takes back an earlier Repaired badge.
- **Settings are no longer lost.** On DigiDesktop the settings file was rewritten at 2:00 PM on Dec 21 with only the few values the installer writes: the VirusTotal key and every other setting were gone, so the MechWarrior 3 repair ran with Windows Defender only. When the app read the settings at the very moment another part of it was saving them, it got nothing back, and its next save wrote that nearly empty copy. Reads (in the window, the server and every task) now wait out a save in progress and then use the last saved copy (config.json.bak, a mirror of every save, so a removed key stays removed; owner-only on Linux). Saves retry while another reader has the file open. The window's own start-up save is now written to a temporary file and swapped in with one Windows call, keeps nested settings (the disc set), and no longer drops settings that are switched off (False or 0), which used to turn them back on at every start. **The VirusTotal key has to be entered again once** in Settings.
- **A paused friend download stays paused when the app closes right after Pause.** Closing didn't wait for the download to save where it stopped, so it came back queued and started again (found by a test that failed on main after 0.16.2). Closing now waits up to 5 seconds for each download to save.
- Repair sources no longer show the temp folder they were unpacked to (`MW3.BIN:\\DATA1.CAB`, not `MW3.BIN:C:\\Users\\…\\Temp\\…`).

### Tested
- An independent review of this release (a separate reviewer reading the code and running scratch tests) found 2 serious and 6 medium problems: reports could still carry links, typed options and some paths; reports were sent without a preview and on by default; the settings backup could bring back a removed key; fully unreadable files inside an archive.org folder were refused; a few matching bytes counted as proof; the PowerShell save wasn't one step; the report link opened from the server; and rim damage was judged by how full the disc is. All are fixed above, each with a test.
- Tests: progress messages name their source number, a download reports its MB and still stops at the size limit, a repair that found nothing and one that repaired a file are both recorded, and the record is never shared with friends.

## [0.16.3] - 2026-12-21

### Improved
- **The Library opens games quickly while a disc is being read.** Opening a game asked Windows, every time, which disc images are mounted (PowerShell) and whether DirectX, DirectPlay and WinCDEmu are installed: about 3 seconds on DigiDesktop when idle, and much longer while the drive was busy reading, because Windows waits on the busy drive to answer. Those answers are now kept and refreshed in the background; a game opens with the last answer at once. After you mount, unmount or install a tool, the app asks again before it answers, so what you see stays right.

### Tested
- Measured on DigiDesktop during a read: the game page's request took 1.4 s, of which 2.1 s (first call) was the helper check and 1.15 s the mount list; the game data itself takes 0.01 s.
- Tests with queries that never answer: a game page answers within 5 s the first time after start and at once after that.

## [0.16.2] - 2026-12-21

### Fixed
- **Eject no longer hangs the app when the drive stops answering.** On DigiDesktop the LG drive stopped answering after a long read; the eject program got stuck inside the drive's driver, where even a forced kill can't end it, and the app waited for it for an hour, so the update refused to install ("a copy is still running"). Eject now gives up after a minute, leaves the stuck program behind and says so: unplug the drive for a few seconds (or restart the PC) to free it. The same applies to the direct eject the app tries second.

### Tested
- Tests with a stand-in program that ignores kills and a driver call that never returns: eject finishes within its time limit and reports the drive as not answering.

## [0.16.1] - 2026-12-21

### Fixed
- **TV and episode DVDs pick the right main feature.** Some DVDs play each episode (or each chapter) as its own program chain. The title set holding them is now measured as a whole: its episodes count together, each one becomes a chapter in the MP4, and a "play all" chain over the same episodes is not counted twice. Before, the single longest chain was compared, so a 20-minute extra could be ticked instead of six 15-minute episodes.

### Tested
- A DVD authored with dvdauthor with three chains in one title set (20 s, 95 s and the first 20 s again): the title set measured 1:55 with chapters at 0:00 and 0:20; the two-title-set DVD from 0.16.0 still picks its 1:35 main feature with chapters at 0:00, 0:30 and 1:10.

## [0.16.0] - 2026-12-21

### Added
- **Save a disc's music as FLAC.** A disc with music tracks (game soundtracks on mixed-mode CDs, music CDs) has **🎶 Save music as FLAC** on its disc card. Every music track becomes a FLAC file that plays anywhere, named from MusicBrainz when the disc is known there (else "02 - Track 02"), with an .m3u8 playlist. Each file is decoded again and its samples compared with the disc's; a file that isn't identical is deleted, and nothing is kept unless every track is proven. When the saved disc isn't offset-corrected yet but the music check found its read offset in AccurateRip, the FLAC files get the corrected samples (the disc image is never changed). The files go in `music\<game>\Disc_NN`; `music.json` lists each track's sample checksum and AccurateRip result. Also `cdarchive.py music --package <game> --disc N`.

### Improved
- **Movies pick the main feature from the DVD's own menus.** The IFO file of each title set is read (it is never encrypted): how long each title plays, where its chapters start, and which audio and subtitle languages it has. The longest title is ticked as the main feature, where before the biggest file was, which on a home-made DVD is often a looping menu or the extras. Each title set is listed with its length, chapters and languages, for example "Title set 2 · 1:35:12 · 24 chapters · English AC-3 5.1 · subtitles: Spanish".
- **DVD chapters go into the MP4.** When one title set is made into a movie and it plays as one stretch, its chapter marks are written into the MP4, so players can jump between chapters. Every audio language is kept.
- The movie log no longer fills with SVT-AV1's start-up lines; only its errors are logged.

### Fixed
- **Renaming a game kept its installed copy, patches and music under the old name.** The game's `play` folder (installed Windows game, its settings), its `patches` folder and its FLAC music now move with it, and moving one disc into another game takes that disc's music along. A folder the new name already has is never overwritten. On Linux the game's app-menu entry follows the new name.
- From an independent review of this release before it shipped:
  - A music, patches or installed-game folder that can't be moved (a player has a file open) no longer leaves a disc half-moved: the disc and its inventory row move first, the folder stays where it was and the move message says so.
  - A FLAC save that fails part-way (a read error, a full disk, the track list can't be written) leaves no files behind, and FFmpeg is always stopped first so Windows can delete its unfinished file. FFmpeg's own error message is shown instead of "Invalid argument".
  - A program with an empty product name no longer gives repair a junk search term.
  - Chapter times on DVDs with camera angles no longer drift: the other angles of a scene are not counted twice.
- **Repair searches by each game's real name.** On a disc that holds several games, a damaged file is searched for under the name of the game it belongs to, read from that folder's program (its version information, or its long file name), so "\BATTLE" is searched as "Battle Realms" and "\AOE2AOK" as "Age of Empires II" instead of the disc's own title.

### Tested
- A DVD authored with dvdauthor (two title sets, chapters at 0:00, 0:30 and 1:10, English audio, Spanish subtitles) was scanned and encoded to AV1: the 1:35 title was picked over the 0:20 one and the MP4 has the three chapters.
- FLAC music: two synthetic music tracks behind a data track were saved with the real command and FFmpeg 6.1; both decoded back to the same samples (SHA-256), a +10 sample offset moved the samples as expected, and a forced mismatch left no files behind. The disc card button was checked at 1400, 900 and 520 px wide in dark and light.
- On the real Games Disk v1 disc 1 image the two game folders were named "Battle Realms" (from Battle_Realms_F.exe, which has no version information) and "Age of Empires II" (from its program's ProductName).

## [0.15.1] - 2026-12-21

### Improved
- **Patches: Download button.** A direct download the lookup found but didn't fetch on its own (an older version, an add-on such as Dungeon Siege's Yesterhaven) now has **Download**: the app fetches it into the library and virus-checks it, with the progress shown in the section. Links to pages with their own download button keep **Open page**. A failed download or a refused file shows the reason under the link.
- Version and Linux labels in the Patches list are coloured badges like the rest of the app.

## [0.15.0] - 2026-12-21

### Added
- **Patches for every game.** Each game in the Library has a Patches section. When a game is added, its official patches are looked up on their own: PCGamingWiki's Patches section (which version, which release, Windows or Linux), soggi.org's archive of official patches (direct downloads, English or international builds) and the Internet Archive. The newest direct download is fetched, virus-checked (VirusTotal by fingerprint, Windows Defender or ClamAV) and kept in `patches\<game>\files`; a file that fails the check is deleted. Sites with their own download page and terms (Patches-Scrolls, PCGamingWiki's file store) open in your browser: download the patch there, then press **+** to add the file. **Install** runs the patch on Windows, or in the game's own Wine prefix on Linux (the setup program is found inside ZIP/7z patches). **Patched copy** builds a separate patched disc image; the original is never changed. The lookup runs again once a month, or when you press the refresh button.
- **Movies are saved as AV1 by default.** SVT-AV1 makes files about half the size of H.264 (and much smaller than DivX) at the same picture, and AV1 is royalty-free; output is 10-bit, which avoids banding in dark scenes. HEVC (x265) and H.264 stay as choices under **Video format** for older TVs and players. When the FFmpeg on this PC has no encoder for the chosen format (Fedora's ffmpeg-free has no x265 or x264), the next best one is used and the log says so. The NVIDIA encoder is used when the card supports that format (AV1 needs an RTX 40 card). The Movies list shows each movie's format.

### Improved
- **Repair finds damaged files inside disc images.** A burned CD that holds a disc image (Dungeon Siege's FLT-DS1.ISO, Vampire's VAMPIR~2.ISO) is opened: the damaged game file inside it (OBJECT_1.DSR) is what gets searched for, proven byte for byte and written back at its place on the disc.
- **Repair uses whole disc images from the Internet Archive.** A disc image inside an archive.org ZIP (redump sets keep "Game (USA).bin" in a ZIP) is fetched on its own, and whole .7z, .rar or image files up to 800 MB (three per item) are opened. Disc images inside downloaded archives and folders are opened too. The read's redump.org names (the data track, the closest entry, images stored on the disc) are searched as well as the title.
- **Repair starts on its own after a read that leaves files damaged** (also after Read damaged parts again): it searches online, proves, virus-checks and writes the fixed copy, so a damaged disc ends up complete whenever a matching copy exists. It waits for the last disc of a set and doesn't run after Stop. Settings → "Repair damaged files on their own after a read" turns it off.

## [0.14.0] - 2026-12-21

### Improved
- **The last sectors of a disc no longer count as damage when they hold no file.** Six of the nine discs saved on Dec 20 that ended "with errors" had only one or two unreadable sectors, the very last of the track, after the end of the file system. A disc written track-at-once (most home-burned CD-Rs) ends each track with two run-out blocks that hold no data and that no drive reads; a drive can also fail the last sectors before the end of a pressed disc. These sectors are now tried in the first pass only (no more minutes of retries), listed as run-out, and a disc whose files and folders are all proven gets the new result **✓ Files verified** (installs and plays exactly like the disc). Such discs can be shared like verified ones.
- **Data + music discs are cut where redump.org cuts them.** When the last one or two sectors before the music do not read as data and lie after the file system, they belong to the music track's pause (152 sectors instead of the usual 150) and are saved as music. Half-Life's data track proved identical to redump.org's track 1 this way (134,667 sectors; the old cut gave 134,669 with two "unreadable" sectors).
- **redump.org is checked at the size its dump has.** A disc whose dump leaves the run-out out is proven by the first sectors of the track; a same-size entry with no matching track no longer names a wrong game (Linux Tools showed "King's Quest V").
- **Library -> ✅ Re-check discs with errors** looks at discs saved earlier with these rules (also `cdarchive.py prove --all`). On the Dec 20 discs: Icewind Dale disc 2, Linux Tools and Vampire disc 2 become Files verified, Half-Life's data track is proven by redump.org (its music tracks still differ between the two reads), Dungeon Siege 1 and 2, Icewind Dale 1, Vampire 1 and Soldier of Fortune keep their real damage inside files.

## [0.13.5] - 2026-12-21

### Added
- **Library at a glance.** The Library page opens with five tiles: games, disc images (and total size), sets missing discs, copies that need attention, and games with no cover art. Click a tile to list just those games; click it again to see everything. Sets missing discs compares the discs you have with how many the set should have (for example Games 1 of 3), so a game split across discs is easy to spot.

## [0.13.4] - 2026-12-21

### Added
- **"Read again later with a better drive" label.** The copy is still made as completely as the drive allows. The label only marks discs worth reading again later. It appears on the disc's page, in a "Read again later" section of the archival report, and in `RESCAN_LIST.md`, a checklist in the library folder. It's based on each disc's saved results, so discs already in the library are labelled too. A disc gets it when:
  - its special-layout sectors are blank, or
  - it has SecuROM or StarForce, which is in the disc's physical layout, or
  - damaged sectors were left unread.
  A disc that matches redump.org exactly never gets it.

### Measured on the GT50N (DigiDesktop, Mafia CD 1, SafeDisc 2.70.030)
- Each protected sector fails in about 11 s whether the drive is set to 1 retry or 30, so 0.13.2's lower retries don't speed up this drive. The setting is kept for drives that honour it, and the drive card now says so.
- The drive refuses those sectors every way it can be asked: raw, as audio, as Mode 2, and with "transfer the block anyway" (TB) on. It hands back no bytes, so only a drive that reads data as audio can copy them. That's why those discs get the label.

## [0.13.3] - 2026-12-21

### Improved
- The drive report card (Settings) shows three more things about the drive:
  - its read cache size;
  - its default read-retry count, and whether the station can lower it inside special disc regions;
  - whether it reads the subchannel Q that song gaps, a hidden track before track 1 and pre-emphasis are measured from.
  On DigiDesktop's GT50N, checked live: 30 retries by default and changeable; Q subchannel readable with valid checksums.

## [0.13.2] - 2026-12-20

### Improved
- Special disc regions read much faster on drives that allow it. Each sector made unreadable on purpose used to cost the drive its full internal retry loop, about 9 s on a GT50N, so a SafeDisc area took 1.5 to 2 hours. Inside those areas only, the station now asks the drive for 1 retry, using MODE SELECT on the error-recovery page. That change lasts only until the drive is powered off, and is put back as soon as the area is done, even after an error. If a read is stopped halfway, the drive's default is restored before the next read. Drives that don't offer the setting read exactly as before. The read log records `protection_retries` and `retries_lowered`.

## [0.13.1] - 2026-12-20

0.13.0 was never published: VERSION said 0.13.0 but the app's three version strings still said 0.12.2, so the
release build stopped. Its changes ship here.

### Fixed
- Music read twice for proof could be answered from the drive's cache on the second pass, so two passes "agreed" without the disc being read again. This happened on short runs of music that fit in the drive's buffer. Before re-reading a music run smaller than about 18 MB, the station now reads about 7 MB elsewhere on the disc, inside the tracks and never in a session gap.
- A test now fails when VERSION and the app's version strings disagree, so a release can't be blocked this way again.
- The pull-request test workflow bootstraps pip on the self-hosted runner, which has no system pip.

## [0.13.0] - 2026-12-20 (not published)

### Improved
- Movie and home-video source copies now write `recovery.jsonl` records for file starts/completions, failed read ranges, successful sector retries, and zero-byte substitutions. Each file completion records expected and actual byte counts and unreadable-sector totals. Recovery-log write failures do not interrupt the source copy.
- Optional compact copy (CHD) for emulators: Settings > "Also save a compact copy (CHD)", or Library health > "Make compact copies (CHD)" for discs already saved. A CHD is kept only after `chdman verify` passes and unpacking it gives back the master's exact bytes; otherwise it is deleted. The CUE/BIN stays the master.

### Fixed
- Windows tray: the menu froze a few seconds after start (`Get-DiskImage` without a path waits for input in the hidden window). Mounted images are now found per CD-ROM volume, and the timer no longer queries disks.
- Opening the station a second time while the first copy was busy for more than 2 seconds could force-close the first copy. It now gets up to 20 more seconds to answer before it is treated as stuck.
- Linux Mount & Play no longer leaves a full-size BIN/CUE in the cache for every CCD/MDS/NRG image mounted; only the cached ISO is kept and old ones are pruned.
- The new pull-request test workflow ran on GitHub-hosted runners; it now runs on the station's self-hosted runner, like releases.


## [0.12.2] - 2026-12-20

### Improved
- Added a One-click archive action: when a disc is already identified, one click starts preservation; otherwise it identifies first and starts automatically only when a meaningful title source is available. Bare volume labels are never silently accepted as the game title.


## [0.12.1] - 2026-12-20

### Fixed
- Windows Mount & Play now strips the selected image extension before looking for its sibling CUE sheet, so music-enabled mounts selected from CCD/MDS/NRG descriptors no longer construct an invalid `Game.ccd.cue` path.
- Added Windows mount regression tests for CCD and MDS selections.


## [0.12.0] - 2026-12-20

### Changed
- Mount & Play now selects track-aware CUE, CloneCD CCD/IMG, Alcohol MDS/MDF, Nero NRG, and ISO images in a safe descriptor-first order.
- Linux Mount & Play normalizes supported non-ISO image formats into a cached read-only data-track ISO using the existing validated image conversion engine; source images remain untouched.
- Added regression coverage for native image selection and required companion files.
- Expanded optical-media research with a GitHub project survey, format preservation rules, and license review.


## [0.11.2] - 2026-12-20

### Changed
- **Branded Windows tray icon.** The tray controller now loads the shipped `cdarchive.ico` instead of the generic Windows application icon. The same icon is used by the main Windows window, installer, Start menu, and desktop shortcuts.


All notable changes to **CD Archive Station**. Versions follow [Semantic Versioning](https://semver.org/).

> [!NOTE]
> `MAJOR` = breaking changes to the archive layout or inventory, `MINOR` = new features, `PATCH` = fixes.

## [0.11.1] - 2026-12-20

### Fixed
- **Stale single-instance recovery.** On startup, reuse a healthy running station. If the old UI server is unresponsive, detect its orphaned station process and stop it before retrying the single-instance mutex. Never terminate an active disc-imaging or movie worker; in that case, preserve the running job and report that the station is still active.

## [0.10.2] - 2026-12-20

### Fixed
- **Nested disc-image reporting no longer crashes when redump.org has no size-matched entries.** Empty candidate lists are now handled safely, and regression tests cover both a missing redump result and an explicitly empty candidate list.

## [0.11.0] - 2026-12-20

### Added
- **Windows notification-area controls.** A persistent tray icon remains available when the Edge app window is closed. Double-click or choose Open to restore the station; the menu exposes physical-disc eject, ISO/VHD image mounting, mounted-image unmounting and opening, current status, stop operation, settings, and exit.
- **Safe tray shutdown.** Exit is refused while a disc job, movie backup, network transfer, or share is active. The tray controller is packaged with both Windows installers and exits when the station server shuts down.
- **Tray-aware lifecycle.** The station server stays available after the main window closes while the tray controller is running; explicit Exit performs orderly HTTP-server shutdown and removes the port marker.

## [Unreleased]

### Added
- **Music CDs get their names: MusicBrainz.** After a read with music tracks the disc's MusicBrainz disc ID is
  computed from the table of contents (checked against MusicBrainz's own worked example) and looked up: album,
  artist, year, country, barcode and every track title go into the read report, `musicbrainz.json` and the
  submission file. A disc MusicBrainz lacks is looked up once more by its track layout (fuzzy). Offline or unknown:
  one plain line, never a failed read. Settings key `musicbrainz` (on by default).
- **Cover art for music CDs**: the cover picker offers the Cover Art Archive's front cover of the disc's MusicBrainz
  release first, then Wikipedia's suggestions as before. Only coverartarchive.org and Wikimedia pictures can be saved.
- **`<disc>.submissionInfo.txt`**: the read's facts in the section layout of redump.org's submission form and MPF
  (title, volume label, barcode, PVD, protection, drive, offset, DAT lines, CUE, MusicBrainz, AccurateRip), ready to
  copy into a submission from a drive redump.org accepts.

## [0.10.1] - 2026-12-20

### Added
- **Automatic update check.** The app looks for a new version about 20 seconds after it opens, then every 6 hours
  while it stays open (Settings: **Check for updates every … hours**, 0 = off). When a newer release with an installer
  is out, a bar at the top says so: **Install update**, **What's new** or **Later** (Later hides it until the next
  version). Nothing is ever installed without your click, and **Install update** waits while a read or another task
  is running. A check that fails (offline, no token for a private repository, GitHub's hourly limit) stays silent.

## [0.10.0] - 2026-12-20

> [!NOTE]
> This release also carries 0.8.6 (several data tracks / music first), 0.9.0 (AccurateRip + CTDB proof, library
> health check) and 0.9.1 (guided disc sets), which were never released on their own.

### Added
- **Disc-signature scan with BinaryObjectScanner.** After every read the saved ISO is scanned by
  [ProtectionScan](https://github.com/SabreTools/BinaryObjectScanner) (MIT), the scanner redump.org's own front-end
  MPF uses. It checks program *contents* for 150+ protections (SafeDisc with its version, SecuROM, StarForce,
  LaserLock, CD-Cops, TAGES, Cactus Data Shield...), where the app's own check only knew a few marker file names.
  Results go into the read report (per file), `protection_scan.json` and the redump submission file; installers and
  packers are listed apart. The scan works on a staged copy of the image's files, never on the drive, and never fails a
  read. Downloaded on first use from the official release (GitHub's SHA-256 checked). Settings: on by default.
- **Recovery files (PAR2).** Every read now saves PAR2 recovery data next to the image (5 % of its size by default,
  about 35 MB for a full CD; Settings: 0-30 %, 0 = off). When the library health check finds a file damaged on disk,
  **🛠️ Repair from recovery files** rebuilds it; a repaired file only counts when it matches its SHA-256 again, and the
  damaged copy is kept if it doesn't. **🧩 Add recovery files to older discs** covers discs saved before 0.10.
  Command line: `cdarchive.py recovery --package P --disc N` / `--all`, `cdarchive.py health --repair`.
  Uses par2cmdline-turbo on Windows (downloaded on first use) and the `par2` package on Linux.
- **Subchannel track map (Q subchannel).** Standard reads and deep reads now ask the drive for each sector's Q
  subchannel around every music track to find where the pause before a song (INDEX 00) really starts:
  - the pause now belongs to that song's file, as on redump.org, so per-track SHA-1s and the CUE match the reference
    (before, the pause was left at the end of the previous song; all audio was kept either way)
  - music track 1 that starts after sector 0 keeps the audio before it (a pause or a hidden track, "HTOA") at the
    start of its file (INDEX 00)
  - CUE `FLAGS DCP` / `PRE` / `4CH` from the track flags; pre-emphasis is named in the notes
  - a drive that gives no Q is reported as such and reads exactly as before
- **LICENSE (MIT)** and **THIRD_PARTY_NOTICES.md** (every helper program the app downloads, with its licence and
  source); both ship with the installers and the Linux packages.
- **docs/CD-CLONING-RESEARCH-2026-12.md**: the December 2026 survey of dumping tools, formats, reusable code and
  licences, with the ranked feature list this release starts on.

## [0.9.1] - 2026-12-20

### Added
- **Guided disc sets: say how many discs, then just feed them in.** Type the title and the disc count in the **Of** box, then press **Start a set of N discs** (or press Read on disc 1 with Of set to 2 or more). From then on:
  - The station asks for each disc in turn ("Put disc 2 of 3 in the tray and push the tray shut by hand"), because drives like the LG GT50N can open the tray but not close it.
  - A disc that goes in is read straight away as the next disc of the same game. No Identify, no typing, no joining games afterwards.
  - Every disc is ejected when it's saved, in every read mode (before, only Deep read could eject).
  - A disc of the set that was already read is refused and ejected. A disc whose label names another disc number ("MAFIA_CD3" when disc 2 is next) waits for **Read it as disc 2** or a swap.
  - A disc that does not save stays next: clean it and put it back in, or press **Skip**.
  - After the last disc the game closes by itself. With skipped discs it closes with those listed as missing. No **Close game** by hand.
  - The set box shows a tile per disc (read, next, skipped), and the Windows notice after each disc says to put in the next one.
- **Command line:** `cdarchive.py set --package P --title T --discs N [--mode standard|deep|raw]` does the same in a terminal: asks for each missing disc (Enter = it's in, `s` = skip, `q` = stop), reads and ejects it, and closes the game. Run it again to carry on where it stopped.
- `image`, `standard` and `salvage` take `--eject`.

## [0.9.0] - 2026-12-19

### Added
- **Music tracks proven without redump.org: AccurateRip and the CUETools database (CTDB).** After every read of a disc with music tracks, the app looks the disc up in both databases (the ones EAC, dBpoweramp, CUERipper and whipper use) and checks every music track (AccurateRip v1 and v2 checksums, CTDB CRC32). When every music track matches and the data track was read twice the same, the disc is **VERIFIED** even though redump.org doesn't list it; a plain drive like the LG GT50N is enough. The read report gets a per-track table, the proof file the checksums, and `music_check.json` the whole answer.
- **🎵 Check music online** (Library, discs with music): the same check for a disc saved earlier. The saved files are not changed; the result says at which read offset they would match.
- **🩺 Library health check** (Library page): re-reads every saved file and compares it with the SHA-256 written when it was read, so a file damaged on disk (bit rot, a failing drive, a sync tool) is found while the disc or a backup can still replace it. `LIBRARY_HEALTH.md` in the library folder lists damaged and missing files and keeps a history; the Library page reminds you after 6 months.
- **Disc facts kept with the image:** the disc's catalog number (the barcode, MCN), each music track's ISRC, CD-Text titles and the number of sessions, read with standard drive commands. Catalog number and ISRCs go into the CUE (redump-style CATALOG and ISRC lines); everything goes into the read report and the proof file. A multisession / CD-Extra disc gets a warning in the notes.
- **docs/ARCHIVING-ISSUES-AND-FIXES.md**: every known archiving problem (drives, damage, layouts, disc signatures, proof, long-term storage), what causes it and what fixes it, with what the app does about each.

### Fixed
- **Music on discs redump.org doesn't know was saved without correcting the drive's read offset** (the drive report card said it was corrected). The offset now comes from AccurateRip's offset-finding checksums (this drive and this pressing), or from the drive's entry in AccurateRip's drive list, and the music files are corrected before their hashes are written.

## [0.8.6] - 2026-12-19

### Fixed
- **Discs with several data tracks, or music first, can now be imaged.** The DreamWorks Monsters vs. Aliens install disc has a small first data track (512 sectors) and a second data track after it. Deep read stopped on it with a traceback, and the fallback to standard reads stopped too. Standard reads now handle any layout of one or two sessions:
  - several data tracks (each gets its own `.bin`; the ISO holds the file system even when it spans tracks)
  - Mode 1 and Mode 2 data tracks (Mode 2 tracks are read raw, Mode 1 sectors are rebuilt as before)
  - music first, then data (no ISO then: mount the CUE)
  - CD-Extra (music in session 1, data in session 2); the gap between sessions is skipped, not read as damage
- Deep read hands such discs to standard reads with a clear note ("deep read does not handle this track layout") instead of "this drive refused direct raw reads".
- Standard reads failed on every disc since 0.8.0 after the first pass (a helper that rebuilds raw sectors had been removed). It is back.
- A disc standard reads cannot handle (three or more sessions) now stops with a plain message instead of a traceback.
- **Standard reads keep every sector that reads in any pass.** A sector the drive refused in one pass but read in the other used to stay zero-filled and counted as damage. It is now written into the image and listed as recovered.
- **The two passes are compared sector by sector.** Before, a sector unreadable in only one pass made the whole track "passes DIFFER". Now only sectors that both passes read, with different bytes, count, and they are listed.
- **Standard reads say what the damage touches**, like deep read: "none of them belong to a file or folder: installing and playing are not affected", or which files are hit.
- **The mount test no longer leaves the ISO mounted.** On a slow disc, listing the files took longer than the 45-second limit; PowerShell was stopped before it dismounted the image, which then locked the game's folder (moving the disc failed with "Access is denied"). It now has 15 minutes and always dismounts.
- Finishing a game that was just renamed or moved stops with "there is no game named ... in the library" instead of a traceback.

- **"Read damaged parts again" with a few sectors left now tries every speed.** Two repair rounds that brought nothing back ended the repair, even with one sector left and the slow speeds (4x, 2x, 1x) still to come, which are the ones most likely to read a marginal burn. With 64 damaged sectors or fewer every round now runs; the early stop stays for big damaged areas.

### Added
- **Disc images stored on a disc are checked too.** A burned CD that holds one file, such as `FLT-DS1.iso`, used to be reported only as "1 file damaged: FLT-DS1.ISO". Now every `.iso` on the disc is opened like a disc of its own:
  - damage is traced to the image's own files (for example `\DSIEGE\RESOUR_1\OBJECT_1.DSR`)
  - when a redump.org entry has a single data track of the image's size, the raw track is rebuilt from the image and its SHA-1 compared, so a burned copy can be proven an exact copy of the original disc (Dungeon Siege (USA) Disc 1, for example)
  - Identify looks the image up by its size, so a burned "dungeon seiged2" CD holding FLT-DS2.iso is suggested as **Dungeon Siege**, disc 2, from redump.org instead of "Dungeon Seiged2"
- A burner's disc number glued to the label ("dungeon seige**d2**") is read as disc 2, so both discs of a set go into one game.
  - the read report gets a "Disc images on this disc" section, after a deep read, a standard read and "Read damaged parts again"

> [!NOTE]
> Deep read itself still reads only one-data-track discs; other layouts use standard reads (two passes, redump.org check).

## [0.8.5] - 2026-12-19

### Fixed
- **Discs of one game stay together, whichever disc is read first.** A disc whose CD label only says which disc it is ("Games Disk 3") named its own game "Games Disk 3", so Games Disk 1, 2 and 3 ended up in three separate games like Mafia's discs once did. The disc number is now dropped from a label-based title, and a game folder already named after one disc ("Games_Disk_3") is joined by the other discs. A game already split can be joined with the library's move-disc button.

## [0.8.4] - 2026-12-15

### Improved
- **Chipped or cracked discs: the readable sectors between the damaged spots are now read.** A chip in the foil hits the same angle once per turn of the disc, so the damage is a row of small spots a fixed distance apart (on Games Disk 1 about every 17 sectors near the outer edge and every 11 near the centre), with good sectors in between. Before, the reader treated the whole stretch as one long bad area and, once its time ran out, left tens of thousands of good sectors unread (Games Disk 1: a 46,580-sector block never tried). Now it spots the repeating pattern, measures the turn length, and from then on reads the good sectors in big fast reads and only tries the expected bad spot of each turn one sector at a time. In a simulated chipped disc the readable sectors left unread dropped from about 25,600 to about 2,900, inside the same time limit.
- **Read damaged parts again** uses the same turn-by-turn reading on a disc saved by an older version, so an old saved read with a big unread block (like Games Disk 1) gets its good sectors back without reading the whole disc again (simulated: 22,140 left unread down to 2,394).
- Sectors that read fine during "Read damaged parts again" are now counted as recovered.

## [0.8.3] - 2026-12-15

### Added
- **Wine extras for old games, per game (Linux, Mount & Play).** Two switches under the Windows version:
  - **Fix old 2D graphics (cnc-ddraw 7.1.0.0, MIT):** a DirectDraw replacement for 2D games from about 1995 to 2005 that show a black, flickering or tiny screen under Wine. It goes beside the game's program.
  - **Faster 3D with Vulkan (DXVK 3.2.1, zlib):** Direct3D 8 to 11 on Vulkan, usually much faster than Wine's own route for 3D games from about 2000 on. Needs the graphics driver's Vulkan support (the switch stays off and says so when it is missing).
  Both are pinned releases checked against their SHA-256 before use, downloaded once, and unpacked without leaving their folder. Switching one off puts back the files it replaced (the game's own ddraw.dll, Wine's own Direct3D DLLs). The DLL overrides travel with the game's Wine folder, so Install, Play and the app-menu entry all use them.
- CD music under Wine stays with CDEmu (0.8.2): the known winmm replacements (ogg-winmm, cdaudio-winmm) are unmaintained and have no licence, so they are not used.

## [0.8.2] - 2026-12-15

### Added
- **Windows games on Linux, done properly with Wine.** Each game gets its own Wine folder (`play/<game>/wine` in the library), so games never disturb each other and removing the folder removes the game. Inside it the archived disc is drive **D:, a CD-ROM with the disc's own label and serial** (copy checks and "insert disc" prompts look at both), the game can't see your home folder (no Z: drive, its Documents/Desktop are its own), and Mono/Gecko download prompts and stray menu entries are switched off. **Install with Wine** starts the disc's installer (the one AUTORUN.INF names comes first), waits until every setup window has closed, then finds the game from the shortcuts setup made. **Play** starts it, and the game gets its own entry in your desktop's app menu (it mounts the disc first). Pick the Windows version the game sees (95, 98, XP, 7, 10). Tested for real with Wine 9.0 (Ubuntu 24.04), 10.0 (Ubuntu 26.04, Debian 13) and Fedora 45's Wine.
- **Add Windows game support** button: installs Wine with its 32-bit part (nearly every game before 2010 needs it) from your distribution's own packages; the system asks for your password.
- **CD music in Windows games on Linux:** with CDEmu (a virtual CD drive, the Linux counterpart of WinCDEmu) discs with music tracks mount as a real drive and Wine plays their music. A **Get it** button installs CDEmu from Debian 13 / Ubuntu 24.10+ or from CDEmu's author (Ubuntu 24.04 PPA, Fedora COPR).
- **DOSBox Staging 0.83.1 on every Linux** (pinned download, checked against its SHA-256): Ubuntu and Debian only offer the old DOSBox 0.74, Fedora 0.82.
- **Friends follow a changed share link by themselves.** When your station starts sharing at a new Cloudflare address it posts the new address, encrypted, to a free notice board (ntfy.sh); your friends' stations pick it up and carry on. Network page: "Post my new link for friends".
- **Read damaged parts again**: for a saved disc with unreadable sectors, after cleaning it or in another drive, only those sectors are read again and the image, checks and report are updated.
- Long file names on discs (Joliet and Rock Ridge), and **Linux game discs** (Loki and friends) are recognised and explained on Mount & Play.
- A clear **No CD/DVD drive found** screen when no drive is plugged in.

### Fixed
- **A drive that stops answering no longer stalls a read for hours.** Seen on Games Disk 1: the USB drive held one re-read command for 3 hours and then hung again. Every drive command now gets cancelled when it has had no reply 20 s after its own time limit; re-reading then stops, everything read so far is saved, and the report says to unplug the drive and plug it back in (then use "Read damaged parts again").
- **A stuck drive no longer fills the app with waiting threads.** The drive light in the side bar asked a wedged drive for its name every 2 seconds and each question got stuck inside Windows (1,299 of them on DigiDesktop, so the app could not even close). Now only one question per drive is open at a time, and after 30 s without an answer the side bar says "Drive stopped answering: unplug it and plug it back in".

### Fixed (Linux)
- Mount failed for every disc with music tracks ("no .iso to mount"): the data track is now mounted (copied once into `~/.cache` when needed), also for the "ISO + WAV" layout.
- Setup programs were not found on a mounted disc whose names Linux shows in lower case.
- Unmount detached every loop device on the PC, including snaps and other people's images; now only the app's own.
- Fedora: the ClamAV signature updater package is `clamav-freshclam`.
- The `sg` module loads at boot (redumper reads through `/dev/sg*`).
- Repair's download folders moved out of `/tmp`, which is memory on Debian 13 and Fedora.

## [0.8.1] - 2026-12-15

### Added
- **Direct transfers between stations.** A friend's download now comes straight from their PC when it can: same home network first, then IPv6, then a port your router opens for the app (UPnP or NAT-PMP, renewed while sharing), then Tailscale. The Cloudflare link is only the meeting point and the fallback, so big discs no longer squeeze through it. The link is encrypted (the friend's station proves itself with a certificate fingerprint handed over through the invite) and each download gets its own one-time key. The Transfers list shows the route ("on your home network", "straight to their PC", "through the Cloudflare link"). Network page: a **Direct transfers** switch; Windows asks once to allow the app through its firewall.
- **Every 8 MB piece of a friend's download is checked** against a SHA-256 list from their station while it arrives. A damaged piece is fetched again (up to 3 more times) instead of throwing the whole disc away at the end.
- **Your drive's report card** (Settings): whether redump.info accepts new dumps from this drive model, its read offset from AccurateRip's list, and what it can do (raw reads, C2 error pointers, cache behaviour).
- **Disc proof file:** every read writes `<disc>.submission.json` with what a redump.info entry needs (drive, firmware, read offset, per-track hashes, the CUE, the volume's dates and the PVD block), and the read report shows when the volume was made.
- **StarForce** is named when its files are on the disc. For StarForce and SecuROM the read report says plainly that the image keeps every byte but not the physical sector layout the game checks.

### Changed
- Before a sector is read again, the drive's own cache is dropped first (Force Unit Access), so a re-read really comes from the disc and not from the drive's memory. Drives that refuse it fall back to the old far-away read.

### Fixed (independent review of 0.8.0)
- A friend's station could send package or file names with `..` or drive letters, very large or compressed ZIPs, or JSON without end; all are now refused, sizes are capped and free disk space is checked before a download starts.
- Image import: a CUE, MDS or NRG could point outside its own folder or describe impossible sector sizes; both are refused.
- The library list (INVENTORY.csv) is now written under a lock, so two jobs finishing at the same moment can't lose a row. Titles and notes starting with `=`, `+`, `@` or `-` can't run as spreadsheet formulas.
- Too many wrong invite codes from one address no longer locks every guest out; only that address waits.

## [0.8.0] - 2026-12-14

### Added
- **Linux (Ubuntu 24.04/26.04, Fedora 45):** `.deb` and `.rpm` packages (`tools/build_linux.py`) with every dependency declared: python3, udisks2, pkexec/polkit, xdg-utils, notify-send, zenity, secret-tool, eject, systemd; recommended: a browser, 7-Zip, DOSBox, FFmpeg, ClamAV (+ signature updates), Wine. The app talks to the drive through SG_IO (`/dev/sr0`), keeps settings in `~/.config/cd-archive-station`, mounts images with udisks, scans downloads with ClamAV, keeps secrets in the desktop keyring, runs Windows setup programs with Wine, and gets redumper's official Linux build (pinned SHA-256) when a redumper read needs it. Disc serials match the ones Windows shows. The in-app updater installs the new package with pkexec.
- `tools/linux_smoke_test.sh`: installs a package in a fresh container and checks every feature that runs without a disc drive, then the whole test suite.
- **Sharing downloads in segments:** guests get Start, Pause, Stop, Restart and Save buttons with a live progress bar, speed and time left. Downloads go on after a pause, a dropped connection, a reload or a closed tab (8 MiB segments, three at once, kept every MiB in the browser's own storage); ZIP64 for copies over 4 GB. The owner's Sharing page shows each guest's progress.
- Progress bars for helper-program downloads and app updates.
- **Add a downloaded game takes any common image:** CUE/BIN (one BIN or one per track, 2048- or 2352-byte sectors, WAV/MP3/OGG/FLAC audio tracks), ISO, CloneCD (CCD/IMG/SUB), Alcohol 120% (MDS/MDF), Nero (NRG), ECM, MAME CHD (chdman: mame-tools on Linux, taken from MAME's official release on Windows), a BIN or IMG with no CUE, or a ZIP/7z/RAR holding one. Each becomes the library's own redump-style image (one BIN per track with its INDEX 00 pregap, or ISO for a one-track data disc) with its own hash list, and is checked: **Verified** when every track is bit-identical to a redump.org entry (which also names the game and disc), **Has errors** when a data sector fails its error check or the download's own hash list (.hashes.txt, .sfv, .md5) doesn't match, otherwise **Added, not in redump**. A progress bar follows the conversion.
- **Network page: your friends' libraries, station to station.** Add a friend once with their share link and invite code (the code is kept encrypted). **Search** every friend's library at once (sortable results, double-click to download), **browse** one friend's whole library, and queue discs. **Transfers** shows each download with a segment bar (what has arrived, what is coming in), speed and time left, with Start, Pause, Stop, Restart, move up/down and Remove; a set number run at once and the rest wait their turn, also across a restart of the app. Finished downloads are CRC-tested and filed in your library (disc images checked against redump.org). Your side: a few **upload slots** (you choose how many) with a first-come queue that friends can see, **trusted friends** whose downloads start without asking you, and an **Uploads** list.

### Fixed
- Imported games showed "Saved with errors" in the Library even when nothing was wrong.
- Linux: sharing kept its state next to the program in /opt, where it can't write; it now lives in ~/.config/cd-archive-station.
- Helper downloads (redumper, FFmpeg, 7-Zip, DOSBox, cloudflared, chdman) gave up after one dropped or stalled connection. They now try again twice, a few seconds apart; a missing file still fails at once.

## [0.7.17] - 2026-12-14

### Changed
- **Station page redesign.** Nothing moves or rescales while a read runs: every live line (phase, title, status, chips, figures) has a fixed height, and the page only rescales when the window changes. Before, a longer status line made the whole page zoom out and back in. A live **Activity** panel fills the space under the disc. The four figures have clearer labels, plus a progress bar and "% proven so far". **How it works** folds away. Chips that don't fit are left out whole, not cut off.
- **Time left** is a range based on the recent pace ("15–25 min"), or "by 5:57 PM at the latest" while a time limit is running. It used to divide the rest of the disc by the average speed since the start, which gave figures like "59 hours". A **Last good read N s ago** chip shows when the drive is stuck on damage.
- **Repair rounds spend time where data comes back.** Sectors that already returned partial data go first, then the edges of each damaged zone. A zone where 12 sectors in a row fail every try, with nothing recovered, is given up, and later rounds only sample it (1 in 64). The rounds stop after two rounds that recover nothing. On a simulated disc with a 2,000-sector dead band plus 20 weak spots, all weak spots are now recovered. Before, the whole time limit went into the dead band.

### Added
- **Damage map in GNU ddrescue format** (`<disc>.mapfile`, 2048-byte sectors) next to each image. A second drive, or `ddrescue -b2048`, can finish just the missing sectors.
- **Keeps the PC awake** during disc reads and repairs (Windows drops this when the job ends).
- **Done notice:** a Windows notification when a read or repair ends, and the window title shows ✓ Done / ⚠ Error until you look.
- **Known-file check:** each downloaded replacement is looked up by fingerprint in CIRCL hashlookup (free, no key; includes NIST's software library). A match is noted in the verdict; it never overrides Defender or VirusTotal.

### Fixed
- Deleting a game from the Library no longer empties every other column of INVENTORY.csv (the file was opened for writing before it was read back), which broke the Library page with "Failed to fetch". The Library also loads when that file lacks a title column.
- Identify no longer names a home-made one-track CD-R after a redump.org game that only happens to have the same size: the game's name must also appear on the disc (label, folders, programs).
- **Defender verdict:** MpCmdRun exits with 2 both for "threat found" and for "the scan failed". A failed scan is no longer reported as a threat (checked on DigiDesktop: a missing file gives exit 2).
- **archive.org downloads:** a file whose listed size differs from the damaged file is skipped, since it cannot be the same file.

## [0.7.16] - 2026-12-14

### Fixed
- **"The tray is open" after replugging the USB drive.** While the drive was unplugged the app switched to an empty virtual drive (Windows' own image mounter) and saved it, so after the replug it kept watching a drive that has no tray. Now the app knows virtual drives by their name, never saves one as a stand-in, goes back to your drive when it returns, and leaves an empty virtual drive for a real one. Settings marks virtual drives in the drive list.
- **Damaged-file list cut short on badly scratched discs.** `read_result.json` kept only the first 5,000 unproven sectors, and the read report, the damaged-file list and Repair all worked from that list. On Games Disc 2 (14,262 unproven sectors) the report named 5 damaged files instead of 10, and Repair would have left over 9,000 sectors unfixed. The full list is now kept as runs (`unrecovered_runs`). For reads made before this version, Repair rebuilds the missing part of the list from the image itself.

## [0.7.15] - 2026-12-14

### Added
- **Finish now and save** (Station, during a deep read): ends the retries early and saves the image with everything proven so far. Damaged spots are still read up to the first failure from each side (cheap), but not scraped or retried; the damaged sectors stay marked so Repair can fill them later. Stop, by contrast, throws the read away.

### Fixed
- A weak band (readable and unreadable sectors mixed, like the start of Games Disc 2) kept the "read up to the scratch" step busy for its whole time limit, sector by sector. It now stops scraping a stretch when half of the recent sectors fail, and leaves the rest to the time-limited repair rounds.
- That step now shows progress ("Damaged spots: 1 of 41, at sector …") instead of the last first-pass line.

## [0.7.14] - 2026-12-14

### Added
- **Repair from the internet, safely.** Library → Repair can now search the Internet Archive by itself (on by default): for the game, and on a disc of many games for each damaged file's own game (its top folder), and takes download links (http, https and public FTP folders ending in /) as well as files and folders on this PC. Torrents and magnet links are never used.
- **Virus check before any downloaded byte is used.** Every file that matches the disc is looked up on VirusTotal by its fingerprint (SHA-256 only, the file is never uploaded; uses your key from Settings) and scanned by Windows Defender. Refused when Defender finds a threat or 3+ VirusTotal scanners call it malicious; 1-2 scanners alone are noted as a warning (old game programs often trip one). A file that could not be checked at all is refused. FIXES.md lists the verdict for each repaired file, and the app log keeps every check.
- The byte-proof rule is unchanged: a file is used only when it equals every byte the disc read.

## [0.7.13] - 2026-12-14

### Fixed
- **Identify kept starting by itself on a scratched disc.** The app identifies a newly inserted disc on its own, and it took a scratched disc that drops out while the drive retries, then comes back, for a new disc, so Identify started again every time it was stopped. The app now counts inserts: the same disc counts again only after the tray was open or the drive was empty. The form is no longer wiped while the drive is slow to answer.

## [0.7.12] - 2026-12-14

### Fixed
- **Scratched discs read in minutes, not hours.** The deep read used to go sector by sector through a scratch (about 10 s per unreadable sector on a slim drive: a 2,000-sector scratch took over 5 hours). Now it jumps past a damaged spot (a bigger jump each time reads keep failing, like ddrescue), reads the rest of the disc at full speed, then comes back and reads up to each scratch from both sides. What stays unreadable goes to the repair rounds, inside the time limit you chose. The same 2,000-sector scratch now takes about 15 minutes in the simulator.
- **Scratched discs no longer stall at the start.** Identify gives up after a few seconds on a disc that is slow to read and shows what it found (with a "Slow disc" note), and the deep read's "Checking disc signatures" step gives up after 20 seconds with short drive commands, then reads the disc as usual (the result notes that the check was skipped).
- **Stop current task** now says "Stopping…" straight away and hides the button. Windows only lets the reader end once the drive answers its last command (up to a minute on a scratched disc); the status then says "Stopped" instead of "Stopped with a problem", and a stopped Identify says to type the title.
- Renaming a game in the Library failed on Windows halfway ("Cannot create a file when that file already exists") when the game had a state file.

### Added
- Settings → **Virus check**: a place for your VirusTotal API key (kept on this PC only, encrypted for your Windows account, never shown again). Downloaded repair files will be checked against it by fingerprint.

### Changed
- **No more "How many discs?" question.** Close game uses the count chosen with "Of" on disc 1 (or stored with the game), else the discs already read. The Library shows "2 of 3 discs read" on games still open.

## [0.7.11] - 2026-12-14

### Changed
- **Identify suggests the game's real title, not the CD label.** Best source first: an earlier read of the same disc (remembered outside the library, so it survives emptying the library; a rename in the Library updates it), redump.org by the disc's exact track layout ("Mafia (USA) (Disc 1)" becomes "Mafia"), the game's own setup files or program, and only then the label, with a "Check the title" note. The panel says where the title came from.

## [0.7.10] - 2026-12-14

### Fixed
- Old app windows piled up: each update or restart opened a new window and left the earlier ones open, showing "Lost contact with the app" (only one copy of the app ever ran; the one-copy check looked at the app, not its windows). Now the app closes every leftover window of its own on start, and an update from inside the app closes the window together with the old version. Other Edge windows are never touched.

## [0.7.9] - 2026-12-14

### Added
- **"Disc 1 of N"** on the Station page: say how many discs the game has when you read disc 1. Every next disc is filled in as the same game with the next disc number (whatever its label or program says), a line shows "Mafia: disc 2 of 3 goes next", and the game closes by itself after the last disc. "Not part of it" ends the set when a different game goes in.

## [0.7.8] - 2026-12-14

### Added
- **Rename a game** (pencil button in the Library drawer): new title and folder name; every disc, copy, report, the inventory and the cover follow. A change of letter case only (MAFIA to Mafia) works too.
- **Move a disc to another game** (folder-arrow button on each disc): for a game whose discs were saved under different names, e.g. Mafia CD 1 as "Mafia_Cd_1" and CD 2 as "MAFIA". Image files are renamed and the cue sheet, dat, hash list, read report and read result follow. Files copied off the disc and read logs never change. A disc number that is already taken is refused.

### Changed
- Identify puts disc 2 of a game in the same game as disc 1 (same CD label apart from the number, or the same name in other letter case), and makes all-capital program names readable ("MAFIA" becomes "Mafia"; short acronyms like GTA stay).
- Pressing Read on a disc that is already saved now says so ("Already saved: Disc 2 of MAFIA is already saved (VERIFIED). Nothing was overwritten…") instead of "Stopped with a problem" with the last read's progress line.

## [0.7.7] - 2026-12-14

### Fixed
- After a disc is ejected, a slim USB drive leaves its tray open (it can't pull it back in). The app said "no readable media" and the Station page said "Waiting for a disc", so a disc sitting in an open tray looked invisible. The app now asks the drive itself: the Station page says **The tray is open** (push it in until it clicks), and Identify says the same instead of "no readable media". A disc that is still spinning up is named too.

## [0.7.6] - 2026-12-14

### Fixed
- A read that was stopped part-way (app closed, Stop pressed) left an incomplete image behind, and reading the disc again was refused with "already holds an image". The leftover is now removed by itself (only when the disc has no result and no inventory entry); the old read log is kept as `read_log.interrupted-<time>.jsonl`.

## [0.7.5] - 2026-12-14

### Added
- 🔒 **special-layout discs read in minutes, not hours.** The deep read now spots SafeDisc and LaserLock (and names SecuROM) from the disc's own files. Their protection area, which sits outside every game file, is read last: the reader learns the pattern of sectors made unreadable on purpose and skips them instead of letting the drive retry each one for ~10 seconds. Every game file is still read and proven as before. Mafia CD 1 (SafeDisc 2) went from a read that stalled at sector 360 to a full read.
- New status **PROTECTED** ("Verified, special layout detected"): every file proven, only the special region's unreadable sectors are blank. It can be shared like a verified disc. The read report has a Disc signature section, and the sector map shows the area in purple.
- Progress keeps updating while the drive retries a damaged spot (it used to look frozen for minutes).
- The read report names the exact protection version from the game's own program (e.g. "SafeDisc 2.70.030"), the way redump's tools do, and says plainly what an image cannot hold (SecuROM's physical checks, LaserLock's ring).
- Unreadable protection sectors are stored the way redump stores them (sync, address, then 0x55 bytes), so they can never be mistaken for data that was read, and a full read ("Maximum" plan) can match redump.

### Changed
- 🗃️ The redump list now comes from **redump.info**, where redump moved in June 2026 (redump.org's list stopped at 58,837 PC discs on 2026-06-15; redump.info has 62,806). It refreshes itself in the background when it is more than a week old; redump.org is kept as a fallback.

### Fixed
- After a drive command timed out (Windows error 121), the next command was often refused too while the drive kept retrying; the reader now waits for the drive to answer first.

## [0.7.4] - 2026-12-14

### Added
- 🎬 Movies: **Find the cover online** looks up the film's poster or DVD cover on Wikipedia (click one to keep it), next to **Pick a frame** for home videos.

## [0.7.3] - 2026-12-14

### Added
- 🖼️ **Cover pictures** for games and movies. Library cards, the movie list and the guests' Sharing page show them.
  - Games: **Find box art** suggests the lead pictures of matching Wikipedia articles (usually the box art); click one to keep it. Or use a picture from the PC.
  - Movies: **Pick a frame** offers five stills from the movie itself.
  - Kept as chosen (JPG, PNG or WebP, never re-encoded) in `artwork\games|movies\<Title>\` in the library, never inside the disc copies, with a note of where it came from.
- **Close game** button on the game itself in the Library (no more typing the folder name on the Station page).

## [0.7.2] - 2026-12-14

### Added
- 🎬 Movies: NVIDIA GPU encoding first with automatic CPU fallback, a new "Best" quality, one continuous MP4 by default with optional split sizes (CD-R, 1 GB, 2 GB, DVD), and the disc's volume label as the suggested title. The original disc files are always kept, even when encoding fails.
- 📤 Sharing: guests get one ZIP per approved disc ("Title - Disc 01.zip"), streamed straight from the library (no temporary copy, starts at once, and the browser shows progress and can cancel). Logs, hash lists and read reports never leave your PC. Guests only see file sizes, never file names.
- 🧹 Sharing page: clear refused and expired requests, revoked and expired invites, or the activity list. logs\sharing.log keeps the full record.
- The Sharing page lists what isn't shared yet and why (for example "not closed yet: press Close game").
- Icon buttons with tooltips for folder, refresh, copy, unmount, test, read-log and clear actions.

### Changed
- Only finished work is shared: a game must be closed and each disc VERIFIED or REPAIRED; a movie only once every MP4 exists.
- Only one copy of CD Archive Station can run on the PC. A second launch shows an "already running" error and brings the open window forward (also covers the classic window and copies from another install folder).

### Fixed
- Shared games could never appear (the "closed" check looked in the wrong folder), and the files copy was never offered (wrong completeness text).

## [0.7.1] - 2026-12-14

### Fixed
- Mount & Play's **Helper programs** list now shows what is really installed when the library is still empty. Before, a fresh install with nothing archived kept showing "Get it" and "Not installed" even after the download or install had finished.
- The list now refreshes every time a download or helper install ends, even a quick one that finished between two screen updates.
- The message under the list says what actually happened (for example "Everything is already installed.").

## [0.7.0] - 2026-12-14

### Added
- 🎬 **Movies** page: back up home videos from CD or DVD (DVD-Video, Video CD, Super Video CD, or plain video files on a disc) into the library's new `movies` folder, or add a video file or folder from the PC.
  - Same library rules as games: `movies\<Title>\Disc_NN\` holds `original\` (the disc's files exactly as read), `movie\<Title>_Disc_NN.mp4` (one per video), a SHA-256 hash list and a log.
  - Scratched spots are read again sector by sector; spots that still fail are left blank and counted in the log.
  - Video CD `.DAT` files (raw CD-XA sectors) are unwrapped before encoding; DVD title sets are joined in order; interlaced camcorder video is deinterlaced. MP4 = H.264 + AAC, three quality levels.
  - FFmpeg is downloaded once on first use (the official Windows builds ffmpeg.org links to, checked against GitHub's SHA-256).
  - DVD layouts that cannot be read completely through the standard filesystem path are detected and reported without producing an incomplete access copy.
- 🔗 **Sharing** includes movies: family can ask for the MP4 (plays anywhere) or the original disc files, with the same approval as games. "Only titles I pick" lists movies too.

## [0.6.9] - 2026-12-14

### Changed
- 💿 Mount & Play mounts discs on the **last free drive letter** (Z:, then Y:, ...), never on a letter the PC already uses (disks, DVD drives, card readers, network shares, also remembered ones that aren't connected). WinCDEmu is now used for ISO images too whenever it is installed, because it lets the app choose the letter; without it, Windows' own mounter picks the first free letter by itself (choosing one needs admin rights). A disc that is already mounted is reused instead of mounted twice.
- 💿 The DOSBox card says plainly that its C: and D: exist only inside DOSBox and never touch the PC's own drives. Mount & Play's "Mounted now" line also lists WinCDEmu drives.

## [0.6.8] - 2026-12-14

### Fixed
- 📦 The MSI setup window failed on new installs with **error 2343**: the folder page opened before Windows Installer had worked out the folders, so the boxes were empty and Install stopped. The page now opens after that step, and the build refuses an MSI with the page in the wrong place.
- 📦 The **Browse...** buttons in the setup window failed with error 2834 (broken tab order). Fixed; the build checks the tab order too.
- 📦 New installs go to `%USERPROFILE%\cdarchive` as documented (before, the MSI fell back to a `cdarchive` folder on the root of the biggest drive). Existing installs keep their folder.

### Changed
- 🪟 Only one copy runs at a time. Starting the app again brings the open window to the front (or reopens the window while a job or a share is still running) instead of starting a second copy.

## [0.6.7] - 2026-12-14

### Fixed
- 🎮 Mount & Play's helper list now refreshes by itself when the game helpers finish installing (it showed the state from before the install until the page was reopened), and a missing helper says **Not installed** in amber instead of showing only a grey dot.

## [0.6.6] - 2026-12-14

### Fixed
- 🎨 Mount & Play: the *Install the missing ones* button now sits on its own line with its note underneath, instead of the note squeezing in beside it. *Add a downloaded game* uses the same labelled fields as the rest of the app. Every page was checked at three window sizes in both themes for anything that overlaps, sticks out of its box or cuts off text.

## [0.6.5] - 2026-12-14

### Added
- 🎮 **Game helpers bar.** When WinCDEmu, the DirectX 9 runtime or DirectPlay is missing, a bar at the top of the app says which ones and offers **Install** (one Windows permission prompt) or **Not now**. *Not now* hides it until the next update, so after a fresh install or any update the question comes back until they are installed.

## [0.6.4] - 2026-12-14

### Added
- 📂 **Setup asks where things go.** The installer's window asks where to install the app and where to keep the library (disc images like ISO and BIN/CUE, fixed and patched copies, logs and installed games), each with a Browse button. Upgrades keep both folders.
- 🎮 **Game helpers.** WinCDEmu (mounts BIN/CUE with music tracks), the DirectX 9 June 2010 runtime and Windows' DirectPlay feature, installed together behind one Windows permission prompt, from setup (a tick box) or from Mount & Play at any time. Downloads come from the official sources and are checked against a pinned SHA-256 and the publisher's signature, and checked again right before they run. Setup also gets DOSBox Staging up front.
- ➕ **Add a downloaded game.** In Library, pick the `.cue` or `.iso` a friend shared: it is copied into your library with its BIN tracks and hash list, and every file is checked against that list, so an incomplete download shows up straight away.

## [0.6.3] - 2026-12-14

### Added
- 🤝 **Share your library with a friend.** Open **Sharing**, start the share link and make an invite code for one person (for 1 to 30 days, all games or only the ones you pick). They open the link, type the code and see your library. They can ask for a download; nothing leaves your PC until you press **Approve**, and an approval lasts 48 hours. Revoke a code any time and they are signed out at once. The link runs through a free Cloudflare tunnel (no port forwarding, no account); `cloudflared` is downloaded from Cloudflare's official GitHub release and checked against GitHub's digest and Cloudflare's signature. Codes are stored only as hashes, wrong codes are rate-limited, and every sign-in, request, approval and download is logged in `logs\sharing.log`.

### Fixed
- 🪟 Setup no longer shows "Setup had problems" after a successful setup (it now reports success to Windows explicitly).

## [0.6.2] - 2026-12-14

Ready for testers on other PCs.

### Fixed
- 💿 **Any CD drive works.** If a drive refuses C2 error pointers, the deep read carries on with plain raw reads, and every sector is still proven by its checksum. If a drive or PC refuses direct raw reads altogether, the read switches to standard reads automatically instead of stopping.
- 🐍 **Python on PCs without winget.** Setup falls back to the official python.org installer (3.12.10, per user, no admin). It only runs it if the file is signed by the Python Software Foundation.
- 🎨 The desktop and Start menu shortcuts use the new app icon.

## [0.6.1] - 2026-12-14

### Fixed
- 💿 **New disc, new details.** Putting in another disc clears the last disc's title, folder name, notes and file summary, and identifies the new disc automatically. *Identify* now always fills in the new title and folder name instead of keeping the old ones.

## [0.6.0] - 2026-12-14

> [!IMPORTANT]
> New archive layout. The library folder now holds `original\` (the disc exactly as read), `fixed\`, `patched\` and `files\`, plus `logs\` and `play\`. A clean disc gets **one** original copy only; the other folders appear only when they are needed.

### Added
- 🔬 **Deep read engine** (`deepread.py`, `scsi.py`, `cdsector.py`): talks to the drive directly (SCSI pass-through, no admin), reads raw 2352-byte sectors with **C2 error pointers**, and **proves every data sector with its own EDC checksum**, so one clean pass is enough. Damaged sectors are repaired with the disc's own **Reed-Solomon P/Q ECC** (C2 flags used as erasures), then re-read in rounds (slower speeds, approach from earlier sectors, cache busting) and **voted byte by byte**, followed by a bounded brute force over the doubtful bytes. A repair is accepted only when EDC and ECC both check. Read plans: quick, deep, max; time limit for re-reads.
- 🗺️ **Damage impact**: unproven sectors are mapped to the files they belong to (`iso9660.py`), with a plain-English verdict ("not affected" / "these files") in the result card, `READ_REPORT.md` and `read_result.json`. Every step goes to `read_log.jsonl`.
- 🛠️ **Repair from other sources** (`repair.py`): point at a patch, another image, a folder or an archive (ZIP/7z/RAR/CAB/EXE through 7-Zip), or search **archive.org**. A file is used only if every byte the disc read cleanly matches it. Output goes to `fixed\` with `FIXES.md`; the original is never changed.
- ⬆️ **Patched copy** builder: applies an official patch to the disc's files and writes a new ISO (`isowrite.py`) to `patched\` with `PATCHED.md`.
- ▶️ **Mount & Play page**: mount in Windows (no admin), unmount, re-test an image against its hashes, install and play DOS games in **DOSBox Staging** with the CD image (with music) as D: and a private C: per game, run Windows installers, optional **WinCDEmu** for BIN/CUE with music. Helper programs are downloaded from their official releases with pinned SHA-256 / GitHub digests.
- 📄 **Logs page**: daily app log (`logs\cdas-YYYY-MM-DD.log`), session log, read report and the sector-by-sector read log per disc, errors highlighted.
- 🗂️ **Copy files out** of any image instead of re-reading the disc.
- 🎨 New app icon, sector map shows proven / repaired / not proven, new Read → Repair → Music → Verify steps.

### Changed
- "Image" now uses the deep read by default (Settings → Read method). Standard reads and redumper stay available.
- File salvage runs only when an image fails, so a clean disc no longer gets a second copy in `files\`.
- Settings: one library folder, read plan, re-read time limit, eject after reading.

### Fixed
- The "unreadable sectors" at the end of the data track on drives without raw reads (e.g. 302 on Alien Legacy, 300 on Malkari) were not damage: Windows returns no data past the end of the ISO 9660 volume. The deep read reads them directly and proves them.

## [0.5.3] - 2026-12-14

### Added
- 📦 **MSI installer** `CDArchiveStation-<version>.msi`: per-user, no administrator rights. Installs to `%USERPROFILE%\cdarchive` (or `INSTALLDIR=...`), adds Desktop + Start menu shortcuts. The first start runs `setup.ps1` in a window (Python check, redumper download with SHA-256 check, `config.json`, redump.org database). Upgrades replace older versions; settings, token and archive are never touched, also not by uninstall.
- 🚀 Release workflow builds the MSI (and the one-file PowerShell installer as a fallback) and publishes both on every version bump.

### Changed
- ⬆️ In-app updater installs the MSI (`msiexec /passive`), falling back to the PowerShell installer for releases without one.
- 🌐 Repository is public: update checks need **no token**. The token in Settings is now optional (private repos, higher rate limit).

## [0.5.2] - 2026-12-14

### Added
- 🔑 **GitHub token in Settings.** Paste a fine-grained, read-only token (Contents: Read on `cd-archive-station`). It is stored in `config.json` encrypted with Windows DPAPI for your account, never shown again in the window, and only sent to `api.github.com`.
- ⬆️ **In-app updater.** *Settings → Updates → Check for updates* reads the latest GitHub Release of the private repo. *Install update* downloads the installer, checks its size and GitHub's SHA-256 digest, closes the app, runs the installer (`-NoShortcuts -SkipRedumpDb`, settings and token kept) and reopens the window.

### Changed
- 📦 Installer ships the modern window (`station_ui.py`, `ui/`) and points the shortcuts at it.

## [0.5.1] - 2026-12-14

### Improved
- ⚡ **Faster standard reads.** Data track is read in 128 KB chunks (was 64 KB).
- ✅ **redump.org proves the first read.** The disc is looked up from its TOC before reading; when pass 1 rebuilds to the exact redump.org SHA-1, the second read pass is skipped for that track.
- 🪟 Window fits the screen with no scroll bar (fit-to-window zoom), default size 1280×800.

## [0.5.0] - 2026-12-14

### Added
- 🪟 **Modern interface** (`station_ui.py` + `ui/index.html`): glass look, light/dark theme, live read map, library with folder browser. Runs as a local-only web app (127.0.0.1, per-launch token) in an Edge app window.
- 🔌 `/api/run` remote control (the classic `gui_command.json` file still works).

## [0.4.1] - 2026-12-14

### Added
- 💿 **Standard-read imager** for drives without raw/scrambled reads: cooked ISO, rebuilt raw Mode 1 sectors, offset-corrected audio, redump.org check.
- 📁 **File salvage**: copies every readable file from a disc into the files archive.
- 📦 **Installer**: one self-contained `Install-CDArchiveStation-<version>.ps1`.

### Fixed
- 🧊 Classic GUI never freezes on a hung drive (background drive polling, helper calls with timeouts).

## [0.3.3] - 2026-12-13

### Added
- 🌡️ **Drive watchdog.** Counts Windows `cdrom` Event 11 ("controller error") as a drive-health signal.
  - Before imaging: 3+ errors in 5 minutes, or a read that never returns (hung drive), stops with `DRIVE_HOT` and a cool-down message.
  - During the read: checks every minute; shows a warning banner and records the peak in the disc notes. The read is never killed.
  - GUI: press **IMAGE** again to override for that one disc (remote: `"force": true`).

### Fixed
- ⏱️ PowerShell/WMI helper calls now time out (a hung drive used to freeze identify forever).

## [0.3.2] - 2026-12-13

### Improved
- 💿 **Scratched-disc recovery:** deep mode now runs 4 refine passes (8x → 4x → 2x → 1x), 3× retries on the 1x pass.
- 🛡️ `--refine-sector-mode`: a sector is only replaced when the new read is fully C2-clean.
- 📡 `--refine-subchannel` and `--overread-leadout` (last audio track may now match redump.org).

## [0.3.1] - 2026-12-13

### Fixed
- 🐛 **Data track corrupted by offset correction.** Re-aligning audio to the redump.org offset also shifted the data track, breaking its sector sync (cue showed `MODE0`). Data tracks and the cue are now kept from the native split; only audio is re-aligned. A sync-header check guards it.
- 🎨 redump.org card was clipped: taller card, wrapped text, plain-English summary ("9 of 11 tracks, different: track 1, track 11").
- 🎨 Inventory **Status** / **redump.org** columns were blank and text boxes lost their dark theme (PowerShell `$t` shadowed the theme `$T`).
- 🎨 "Finished: ..." stage text was cut off by the big percentage.

## [0.3.0] - 2026-12-13

### Added
- **Output choices:** Auto, ISO (+ WAV for music tracks, BIN/CUE master kept), BIN/CUE, ZIP (BIN/CUE inside, CRC-tested).
- **Drive health check** before every dump: timed test read, stops with `DRIVE_SLOW` below 0.5 MB/s and names CPU-hogging processes.
- **Deep recovery:** up to three refine passes at 8x, 4x and 1x for unreadable sectors.
- **ISO mount test:** mounts the ISO and compares every file name and size with the disc.
- **Fingerprints:** `<disc>.hashes.txt` (size, CRC32, MD5, SHA-1, SHA-256) and a clrmamepro `.dat` per disc.
- Version number shown in the window title.

## [0.2.0] - 2026-12-13

### Added
- **redump.org verification** against the local IBM PC datfile, with automatic audio offset correction (re-split with `--force-offset`).
- Dark-theme GUI: live percentage, speed, ETA, SCSI/C2 tiles, disc map with track layout, redump.org badge, inventory table.
- Stage reporting from the CLI to the GUI.
- Remote control through `gui_command.json`.

## [0.1.0] - 2026-12-13

### Added
- `cdarchive.py` workflow: identify, image with redumper, verify by second read, SHA-256, inventory, reports, auto-eject.
- WinForms GUI with archive tree, editable archive folder, desktop and Start menu shortcuts.
