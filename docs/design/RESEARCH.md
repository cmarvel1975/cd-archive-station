# Research behind the redesign (December 2026)

## Audit of the old look (0.24.0)

| Finding | Effect |
|---|---|
| Purple-to-blue gradients on buttons, bars, the logo and the hub number; a moving "aurora" background, a grain overlay, and glass cards with blur | Looked like a generic template rather than a product; there was no single brand colour, and the background moved while you read |
| Emoji used as icons (buttons, notices, badges, network kinds) | Two icon languages, which also render differently on Windows and Fedora |
| The Disc Library was a text list with a 56 px thumbnail | The owner's library has box art for almost every game, but the art was hidden |
| Books were in one column | Wide screens wasted half the page |
| No phone layout: the app was zoomed down to a 1400 px design | Unreadable on a phone or a narrow window |
| Long status labels ("Verified · copy-protected") | Fine in a list, but they overflow a card |
| Empty libraries showed a line of grey text | Gave no next step |

## Who uses it

- People with a shelf of old PC game discs, rule books and manuals, and
  now music and videos from archive.org.
- They are not always technical (the owner asked for plain words, no
  silent buttons, and progress on every long step).
- They use it on a desktop PC while a disc reads for an hour, and sometimes
  check on it from another device or a narrow window.

## Comparable products (studied, not copied)

| Product | What it does well | What we took |
|---|---|---|
| **LaunchBox / Big Box** | The box art grid is the library, and the details page has the art beside the facts ([docs](https://feedback.launchbox-app.com/help/articles/7963348-customizing-launchbox-desktop-themes-layouts-game-details-and-image-types), [views](https://feedback.launchbox-app.com/help/articles/2781973-launchbox-views-reference)) | Cover-first library cards; the game page keeps the art with the copies |
| **Playnite** | Grid, details and list views over the same library; a calm dark default ([forum](https://playnite.link/forum/post-4966.html)) | A neutral dark base with one accent |
| **Plex (2024 redesign)** | Home is a set of rows of posters, not menus ([TechCrunch](https://techcrunch.com/2024/11/22/plex-redesigns-its-app-to-look-more-like-a-streaming-service)) | Home's "On your shelf" row of the newest games |
| **Jellyfin** | Community redesign talk: fewer, larger posters and less chrome ([forum](https://forum.jellyfin.org/t-jellyfin-home-redesign?pid=73163)) | Covers do the work; no extra panels |
| **redump.org / dumping tools** | Exact, verifiable language | Short, honest badges: Verified, Repaired, Has errors |

**How we differ.** None of these prove a copy. Our verdict badge sits on the
cover itself, so trust is visible at a glance.

## Colour and accessibility

- Use one accent and keep status colours separate from it. Test contrast on
  the real surfaces, not on white ([Chrome color guidance](https://developer.chrome.com/docs/modern-web-guidance/guides/visual-design/color),
  [Primer](https://primer.style/guides/accessibility/color-considerations)).
- In dark mode, avoid pure black and pure white, and soften saturated
  colours ([dark mode accessibility](https://www.accessibilitychecker.org/blog/dark-mode-accessibility/)).
  So the background is `#0F1217` and text is `#EDEFF3`.
- Never use colour alone: every badge has words, and the dot is extra.

## Decisions

| Decision | Why |
|---|---|
| Keep the name CD Archive Station | The owner decided (2026-12-24) |
| Gold as the one brand colour | The "gold master" disc means a proven copy. It stands out on dark and on paper, and it doesn't clash with the green, orange and red status colours |
| Remove glass, aurora, grain and gradients | The owner's brief said to avoid them; they also cost GPU time while a disc reads |
| System fonts only | Works offline and adds no files or licences |
| A phone layout from 820 px down, with no zoom | The old zoom made a phone unreadable; above 820 px, the zoom still fits the Disc Reader on screen |
| Short badges on covers, with the full verdict as the tooltip and on the game page | Covers have little room, and the full words stay one hover away |
| No new libraries or build steps | The UI stays one HTML file that the Python server ships |
