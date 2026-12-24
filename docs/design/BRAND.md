# CD Archive Station: brand identity

## What the product is

CD Archive Station is a home archive. It reads game CDs and DVDs into exact,
proven copies, and it downloads games, books, videos and music from archive.org.
It plays the games, and it shares the library with friends. It runs on one PC
(Windows or Fedora) and opens in its own window.

**Audience.** Collectors and families with a shelf of old game discs and
manuals. Many are not technical. They want to know that a copy is good, and
they want to find things by their box art.

**Position.** It is a preservation tool first, with a library on top. Where
LaunchBox and Playnite launch games and Plex streams media, this app proves
the copy (checksums and redump.org) before anything else. That proof is
what sets it apart, so the identity is built around trust: calm, exact and
archival.

**Personality.** Careful, plain-spoken and warm. It uses no hype and no neon.

## Name

The name stays **CD Archive Station** (the owner decided on 2026-12-24). The
installer, Start menu entry, folders and package names are unchanged.

## Logo and app icon

`assets/brand/logo.svg` is drawn on a 64-unit grid.

- A dark rounded tile (`#14181E`, radius 14).
- A disc ring (`#353C48`, 7 wide).
- A **gold arc** (`#E8B04B`) over the top-right quarter. It is the "gold
  master" disc and the part of a disc that has been read and proven. It is
  the one brand mark.
- A light hub with a centre dot (`#EDEFF3`).

The tile stays dark in both themes, so the icon looks the same everywhere.
It reads at 16 px: at that size the gold arc and the hub are what you see.
The arc turns slowly while a disc is being read (and stays still when the
system asks for reduced motion).

| Use | File |
|---|---|
| In-app (sidebar, phone top bar) | inline SVG, the same paths as `logo.svg` |
| Windows app icon, MSI, shortcuts | `installer/cdarchive.ico` (16, 24, 32, 48, 64, 128 and 256 px, PNG inside) |
| Fedora desktop icon | taken from the 256 px image in the `.ico` by `tools/build_linux.py` |
| Large renders | `assets/brand/logo-256.png`, `logo-512.png` |

## Colour

There is one brand colour, **Gold Master**, and it is used sparingly: the
logo arc, the main button on each screen, the selected menu item, progress
bars and focus rings. Status colours are kept apart from the brand, so that a
badge is never mistaken for decoration.

| Role | Dark | Light |
|---|---|---|
| Brand (fills) | `#E8B04B` | `#E3A63A` |
| Brand (text and links) | `#F2C46B` | `#9A6400` |
| Text on brand | `#1B1405` | `#1B1405` |
| Background | `#0F1217` | `#F5F3EE` (warm paper) |
| Sidebar | `#12161C` | `#EFECE5` |
| Surface (cards) | `#171B22` | `#FFFFFF` |
| Raised (inputs, buttons) | `#1D222B` | `#F6F4EF` |
| Hairline / strong line | `#262C36` / `#343B47` | `#E4DFD5` / `#D3CCBF` |
| Text / secondary / muted | `#EDEFF3` / `#BAC1CC` / `#8F97A5` | `#1A1D23` / `#3D434E` / `#5F6672` |
| OK (verified) | `#4CC38A` | `#0F7146` |
| Warning (repaired, has errors) | `#F29A4A` | `#A54A0B` |
| Bad (failed) | `#EF5E6E` | `#C62F42` |
| Info (added, in progress) | `#6CA8F0` | `#2862B8` |
| Copy protection | `#A78BFA` | `#6D4FD8` |

Contrast was measured against the card surface. Body text, secondary text
and muted text all pass WCAG 2.2 AA (4.5:1) in both themes. Text on the
brand colour is about 10:1.

## Type

- The app uses system fonts only, so nothing is downloaded and it works
  offline: Segoe UI Variable on Windows, then Inter, Noto Sans or Cantarell
  on Fedora.
- Headings use the Display cut at weight 650 with slightly tight tracking.
  Body text is 15 px at line height 1.5.
- Scale: 12.5 / 13.5 / 15 / 17 / 20 / 26 px.
- Numbers in stats and speeds use tabular figures, so they don't jump.

## Shape, depth and motion

- Radius: 6 px (badges, covers), 10 px (buttons, inputs), 12 px (cards).
- Depth: cards are flat surfaces with a hairline border and a 1 px shadow. A
  larger shadow appears only on hover. There is no glass, blur or glow.
- Motion: 120–200 ms with ease-out. Covers lift 2–3 px on hover. All motion
  stops when reduced motion is set.

## Imagery

- Box art is the hero. Game covers are shown at 2:3 with `object-fit: cover`
  on a neutral surface.
- A game with no art shows a calm disc drawing and the words "No cover yet",
  never a fake cover.
- Book covers are 92 × 124 px with a hairline border.

## Icons

- Line icons on a 24-unit grid with a 1.8–2 px stroke and round caps, in the
  current text colour.
- The menu, buttons and notices use no emoji: one icon language throughout.
