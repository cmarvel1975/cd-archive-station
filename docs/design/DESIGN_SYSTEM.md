# Design system

Everything lives in `src/ui/index.html`. The tokens are at the top of the
`<style>` block under `DESIGN TOKENS`. A new screen must use these tokens
and components, never raw colours.

## Tokens

| Group | Tokens |
|---|---|
| Surfaces | `--bg`, `--bg2` (sidebar, status bar), `--surface` (cards), `--surface2` (inputs, buttons), `--surface3` (hover) |
| Lines | `--line` (hairline), `--line2` (control border) |
| Text | `--text`, `--text2`, `--muted` |
| Brand | `--brand` (fill), `--brand-strong` (hover and brand text in light), `--brand-ink` (text on brand), `--brand-soft` (selected background), `--brand-line` (hover border), `--ring` (focus) |
| Status | `--ok`, `--warn`, `--bad`, `--info`, `--prot`, each with a `-bg` tint |
| Shape | `--r-sm` 6, `--r-md` 10, `--radius` 12 |
| Depth | `--sh-1` (resting), `--sh-2` (hover, drawers) |
| Type | `--body`, `--disp`, `--mono` |
| Motion | `--t-fast` .12 s, `--t-med` .2 s, `--ease` |

The old names (`--accent`, `--panel`, `--panel2`, `--fill`) point at the new
tokens, so older screens follow the palette. Use the new names in new work.

## Components

| Component | Class | Use |
|---|---|---|
| Card | `.card.glass` | Every panel. A flat surface with a hairline border. |
| Page header | `.top` with `h1`, `p` and the page's buttons | One per page, with at most one `.btn.primary`. |
| Button | `.btn`, `.btn.primary`, `.btn.soft`, `.btn.danger` | Primary is the page's main action. Soft is a repeated per-item action (Read on every book). |
| Icon button | `.iconbtn` | Always has `title` and `aria-label`. The owner prefers icon buttons with tooltips over worded buttons where a row is crowded (page headers, tool rows). |
| Status row | `.healthbar` | One line: a status dot, the result, then icon buttons. Rare tools go in a `details.tools` menu. Never a full coloured block. |
| Field | `label.f` and `.in` | Every input has a label. Inputs are 16 px on phones, so iOS doesn't zoom. |
| Badge | `.badge.b-ok`, `.b-warn`, `.b-bad`, `.b-info` | A coloured dot and words. No emoji. |
| Copy chip | `.cp.original`, `.fixed`, `.patched`, `.files` | Which copies a game has. Cards show only the copies it has. |
| Cover card | `.poster` (Disc Library) | A 2:3 cover, a short status badge on the cover (the full verdict is the tooltip), title (2 lines), discs and size. Opens with click, Enter or Space. |
| Shelf | `.shelf` and `.shelfitem` | A horizontal row of covers (Home, "On your shelf"). |
| Book card | `.book` | A 92 × 124 cover, title, year, author, format and size, then the actions. Two columns on desktop, one on phones. |
| Empty state | `emptyState(icon, title, text, button, target)` | An icon, what is missing, and the one button that fixes it. The button does what the page's own button does (`data-same`). |
| Connections table | `.cnrow` | Live rows that update in place, so nothing jumps. |

## Layout

- **Desktop (wider than 820 px).** The sidebar is 256 px and the content is
  the rest. The window still zooms so the Disc Reader fits without
  scrolling (designed at 1400 px).
- **Phone and small tablet (820 px and below).** There is no zoom. A 56 px
  top bar shows the menu button, the logo and the page name. The menu is a
  drawer that closes on a choice, on Escape, or on a tap outside it. Grids
  and form rows stack into one column. Touch targets are at least 44 px. On
  the Connections table, only the state, file and speed columns show.
- **Rules.** Boxes never overlap or touch (checked on every screen at 390,
  768 and 1440 px wide). Live text has a fixed height, so the page doesn't
  move while you read.

## Interaction

- Hover: the border turns to `--brand-line`, and cards lift 2 px.
- Focus: `--ring` on buttons, menu items, cover cards and inputs. Every
  control can be reached with the keyboard.
- Selected menu item: a `--brand-soft` background, a 3 px brand bar, and a
  brand-coloured icon.
- Loading and progress: thin bars in `--fill`. Long steps always show
  progress in words too.
- Reduced motion: every animation and transition is off.

## Writing

- Use plain words in short sentences. Say what happened and what to press.
- Buttons are verbs ("Find music", "Read", "Carry on").
- Empty states say what is missing and offer the one action that fills it.
