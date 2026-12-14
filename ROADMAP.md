# 🗺️ CD Archive Station — Roadmap

> [!NOTE]
> Versions follow [SemVer](https://semver.org). Every release bumps `VERSION`, `APP_VERSION` (Python), `$AppVersion` (GUI) and gets a `CHANGELOG.md` entry.

## 📍 Where we are

| Version | Status | Theme |
|---|---|---|
| 0.1.0 | ✅ Shipped | CLI imaging + inventory |
| 0.2.0 | ✅ Shipped | Dark GUI, redump.org matching, audio offset |
| 0.3.0 | ✅ Shipped | Output choice (ISO / BIN+CUE / ZIP), preflight, deep recovery, hash manifests, mount test |
| 0.4.x | ✅ Shipped | Standard-read imager, file salvage, installer |
| 0.5.x | ✅ Shipped | Modern UI, GitHub Releases, in-app updater |
| 0.6.0 | 🛠️ Now | Deep read (C2 + EDC/ECC repair), repair/patch, Mount & Play, logs |
| 1.0.0 | 🎯 Goal | All ~20 game CDs archived, stable release |

## 🛠️ 0.4.0 — Reverse prompting

The app asks **you** when it isn't sure, instead of guessing.

- [ ] **Title confirmation** when identification confidence is low (no redump match, no readable metadata)
- [ ] **"How many discs in this box?"** at the start of each package; warns if you try to finish early
- [ ] **Missing disc nudge** — "Disc 2 of 3 not imaged yet. Insert it or mark it missing?"
- [ ] **Errors decision** — on COMPLETED_WITH_ERRORS: *Retry deep / Clean disc and retry / Accept*
- [ ] **Duplicate check** — "This disc matches an image you already have. Skip?"
- [ ] **Package notes prompt** — box condition, serials, manuals (saved to SOFTWARE_METADATA.md)
- [ ] Version shown in title bar and every report

## 📦 0.5.0 — Distribution

```mermaid
flowchart LR
  A[git tag v0.5.0] --> B[Build script]
  B --> C[CDArchiveStation-0.5.0-setup.exe]
  B --> D[CDArchiveStation-0.5.0-portable.zip]
  C --> E[GitHub Release]
  D --> E
  E --> F[In-app update check]
```

- [ ] Bundles **embedded Python** (no install needed)
- [ ] Downloads **redumper** from its official GitHub release on first run, verifies SHA-256
- [ ] Creates Desktop + Start menu shortcuts, uninstaller
- [ ] Inno Setup installer + portable ZIP
- [ ] **Update check**: compares `VERSION` with the latest GitHub release
- [ ] Code signing (optional, needs a certificate)

## 💿 0.6.0 — Deep read, repair, Mount & Play

- [x] Raw READ CD with C2 pointers through SCSI pass-through (no admin)
- [x] EDC proof per sector, RS P/Q ECC repair with C2 erasures, re-read rounds, byte voting
- [x] Unproven sectors mapped to files, plain-English verdict
- [x] Repair from patches / other copies / archive.org (byte-proven only) → `fixed`
- [x] Patched copy → `patched`
- [x] Mount / unmount ISO natively (`Mount-DiskImage`), image re-test
- [x] DOSBox Staging install / play with the CD image as D:
- [x] BIN/CUE with music through WinCDEmu (optional driver)
- [ ] Sub-channel (Q) capture into `.sub` where supported by the drive and media.
- [ ] Second drive: merge reads from two drives
- [ ] Known patch catalogue per game (official patch download + checksum)

## 💡 Ideas backlog

| Idea | Value |
|---|---|
| Cover / box photo per package | Visual library |
| Library view with search & filters | Find games fast |
| Export inventory to HTML / CSV | Share the collection |
| Drive health panel (speed history) | Catch "slow mode" early |
| Batch queue for multi-disc boxes | Fewer clicks |
