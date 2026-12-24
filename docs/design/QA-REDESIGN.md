# Test report: the 0.25.0 redesign

**Scope:** `src/ui/index.html` (looks, layout and a few small behaviour
fixes), the logo and the app icon. No API, data format, file layout or
feature was removed or changed.

## How it was tested

1. **Unit tests.** The full suite was run in two halves (the single
   runner times out on one long run). There is a new `tests/test_brand.py`
   with 16 checks:
   - both themes set every token, and no aurora, grain, blur or gradient
     buttons are left;
   - the logo files exist, and the `.ico` has the 16, 32, 48 and 256 px sizes;
   - the phone bar, menu button and drawer are there, with no zoom on a
     phone, and Escape closes the menu;
   - cover cards, "No cover yet", short badges, the keyboard, empty
     states and the Home shelf;
   - no emoji icons, and every icon button has a tooltip and a label.
2. **Click-through in Chromium** (Playwright, with a stand-in `/api` that
   returns data shaped like the owner's real library: 24 real game titles,
   one still being read, 18 books; covers are drawn stand-ins). These
   checks were run:
   - On a phone (390 × 844): the menu opens, closes after a choice, closes
     on Escape and on a tap outside, and the page title follows the choice.
     Nothing sticks out sideways and the zoom is 1.
   - On a desktop (1440 × 900): the Home shelf shows 10 covers, and a
     click opens that game. 24 cover cards, all labelled. Enter on a card
     opens it. The empty Audio Library button opens Internet Archive Search.
     The theme switch works. Every icon button has a tooltip and a label.
     The library tiles filter (24 to 3 and back) in both themes.
   - On all 13 screens at 390, 768 and 1440 px: no element sticks out of
     the page, and no two cards overlap.
   - Page errors: none.
3. **Screenshots** of every screen in dark and light, at 1440 and 390 px,
   were looked at by eye.

## Results

| Check | Result |
|---|---|
| Brand and UI tests (`test_brand`, `test_ui_messages`) | 18 passed |
| Full suite, both halves | see the pull request |
| Overflow and overlap, 13 screens × 3 widths | 0 found |
| Click-through, phone and desktop | all passed, 0 page errors |

## Problems found and fixed while testing

| Problem | Fix |
|---|---|
| Cover cards kept the old two-column list grid | Cards lay out as a column |
| Long verdicts ("Verified · copy-protected") ran off the cover | Short badges on covers, with the full words as the tooltip |
| The phone bar title read "Downloads1" (the badge number) | Only the menu item's words are used |
| The Disc Reader's big disc overlapped its form on a phone | The page stacks below 820 px |
| The book search row squeezed its label on a phone | Form rows stack on a phone |
| **Old bug:** the Games and Disc images tiles in the Disc Library always had a "selected" outline | Plain counts are no longer buttons. Only the list tiles can be picked, and only the picked one is marked |
| Emoji left on the game page (Mount & Play, Check music online, Copy files out), the report button, the library health button, drive-health causes and network badges | Words or line icons |

## Limits

- The stand-in API doesn't cover every field (Share and Settings log two
  harmless "undefined" warnings in the stand-in only). Those screens were
  looked at, but their live data comes from the real app.
- Real covers come from the owner's library. The screenshots in the
  project folder use drawn stand-ins, so no one's library is published in
  this public repository.
- The Windows window size and zoom above 820 px are unchanged, so the
  Disc Reader still fits without scrolling. That is checked on the real PC
  after install.
