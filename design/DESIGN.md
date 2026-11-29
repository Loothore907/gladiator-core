# The Gladiator Bench look

This is the look of the home page at https://gladiatorbench.com (`website/`, live since 2026-11-28), written down so
the project's other pages can match it. The home page is the reference: where this guide and `website/styles.css`
differ, the stylesheet is right and this guide is out of date. `design/tokens.css` holds the same values as CSS
variables, for a page to copy in; `tests/test_design.py` checks that its values are still the home page's.

## The idea: an arena

Two models enter the same arena, walk the same scenario and meet at one sealed record. Everything on the page says
that in the same few ways:

- **A deep teal arena** for the bands that frame the page (top bar, hero, closing band, footer), with **sand** on it
  for the things to press and the figures to read.
- **Two lanes, always the same two colours.** Blue is model A, orange is model B, everywhere: routes in the hero,
  the top edge of each side's tile in a match, the cells of a tally, the bars of a split. A page never swaps them
  and never uses either for anything else (no blue buttons, no orange warnings).
- **Green for a verdict**, and only for one.
- **Light, quiet bands in between** for reading: white (or near black in dark mode), with a soft panel tint to set
  one band apart from the next.

## The name

The site and the brand are **Gladiator Bench**: two words, both capitalised, every time. "Gladiator" alone is a
film's name in search and a dozen products', so a page never calls itself that. Its parts are named after it:
**Ledger** and the **race runner**, never "Gladiator Ledger" or "Gladiator Race".

- **The wordmark** next to the helmet reads "Gladiator Bench" on every page, in the top bar and the footer.
- **Page titles** are the page's own name, a middle dot, then the brand: `Ledger · Gladiator Bench`,
  `Race runner · Gladiator Bench`, `Nothing at this address · Gladiator Bench`. The home page is the brand first,
  then its line: `Gladiator Bench: which of two AI models does this task better?`.
- **Share cards** use the same title as the page (`og:title`, `twitter:title`), and `og:site_name` is always
  `Gladiator Bench`. A share picture shows the page's own name large and the brand with the mark above it.
- **The small label above a headline** is just the part's name: "Ledger".
- **Search data** (JSON-LD) names the site and organisation `Gladiator Bench` and a part by its own name, with
  `isPartOf` pointing to the site. `llms.txt` lists the parts the same way.
- **In running text** the brand is "Gladiator Bench", the open-source engine is "the Gladiator Bench engine", and
  a part is "Ledger" or "the race runner".
- **Code keeps its names.** The `gladiator` command, the `gladiator-core` and `gladiator-ledger` repositories,
  and the domain `gladiatorbench.com` are names a person types; they are not the brand and stay as they are.

## Colour

| Token | Light | Dark | Role |
|---|---|---|---|
| `--bg` | `#ffffff` | `#0d1415` | the page |
| `--ink` | `#111a1c` | `#e9eeee` | text |
| `--muted` | `#4b5759` | `#a4b0b2` | secondary text, captions, a band's intro |
| `--line` | `#dfe3e2` | `#263133` | hairlines, card borders |
| `--panel` | `#f3f5f4` | `#141d1f` | a tinted band, an inset, a code block |
| `--link` | `#2a63bb` | `#8db8f2` | links in text and cards |
| `--focus` | `#1a6fd6` | `#8fd3ff` | the keyboard focus ring |
| `--arena2` | `#082c30` | same | top bar, footer, top of the hero; the `theme-color` |
| `--arena` | `#0b3a3f` | same | lower half of the hero gradient, step numbers (dark mode: `#2b5a5e`) |
| `--arena-muted` | `#cfe1e0` | same | body text on the arena |
| `--arena-faint` | `#a9c4c3` | same | small notes on the arena |
| `--arena-focus` | `#8fd3ff` | same | the focus ring on the arena |
| `--sand` | `#e8d6b0` | same | primary button, big figures, highlights on the arena |
| `--sand-hover` | `#f3e4c4` | same | primary button on hover |
| `--sand-ink` | `#1b1608` | same | text on sand |
| `--a` | `#2f6fd0` | same | model A, the blue lane |
| `--b` | `#dd7430` | same | model B, the orange lane |
| `--win` | `#17693d` | same | a verdict panel, the laurel |
| `--seal` | `#a3322a` | same | the wax seal of a sealed record (drawings only) |
| `--brand-teal` | `#0d5c63` | same | the favicon's ground, the Ledger page's accent |

The arena, the lanes and the verdict keep their colours in dark mode: they are the brand, and they already sit on
dark grounds. One exception: where a lane colour is text or a thin line on a dark reading band (a page's
evidence, not the arena), it takes a lighter tint of the same hue so it stays readable: `#6aa5e6` for A,
`#e39a5a` for B. Only the reading bands switch. A page follows the visitor's setting (`color-scheme: light dark` and
`prefers-color-scheme`); it has no switch of its own.

Text on a colour: white on the arena, on blue, on orange (14px bold and up) and on green; `--sand-ink` on sand.
Arena labels on the hero picture are `--sand-ink` on sand at 92% (`rgba(246, 212, 154, 0.92)`).

## Type

Three fonts, self-hosted (no font service), SIL Open Font License 1.1, latin subsets. Files and licences:
`website/fonts/`.

| Use | Font | Settings |
|---|---|---|
| Headings, the brand, big figures | Archivo (`--display`) | weight 750 to 850, `font-stretch: 112%` (brand 118%), `letter-spacing: -0.02em`, `line-height: 1.05`, `text-wrap: balance` |
| Everything else | Inter (`--sans`) | 16px, `line-height: 1.55`; 600 for bold |
| Commands and code | JetBrains Mono (`--mono`) | 500, 0.92em in text; 12.5px/1.5 in a block |

Sizes: `h1` `clamp(34px, 5.2vw, 60px)` weight 850; `h2` `clamp(28px, 3.6vw, 42px)` weight 800; `h3` 21px weight 750
(19 to 20px in dense grids). A band's intro and the hero lede: 17 to 18px in `--muted` (or `--arena-muted` on the
arena). Captions and notes: 13 to 15px. Big figures: Archivo 800, `clamp(28px, 3vw, 40px)`, in sand.

Preload the two fonts the first screen needs (Archivo and Inter); JetBrains Mono can load late.

## Space, width and shape

- **Bands.** The page is a stack of full-width bands. Each has `padding: clamp(36px, 5vw, 80px) max(5vw, 16px)`
  (`--band-y`, `--pad`) and a centred content column of at most 1240px (`--wrap`).
- **A band's head.** Two columns: the heading on the left, a short `--muted` intro on the right, bottom-aligned,
  34px above the content. One column under 900px.
- **Grids.** Cards and steps sit in equal columns with a 20px gap (12px for the small four-part flow): four, three
  or two across on a wide screen, two at 900px, one at 600px.
- **Radii.** 6px tags and focus rings; 8px code blocks; 10px buttons; 12px list items, tiles and picture panels;
  14px the figures strip; 16px step cards; 18px cards, the verdict and the arena frame.
- **Breakpoints.** 1100px (labels on the arena picture give way to the legend), 900px (two-column parts become
  one, the closing picture goes on top), 760px (the arena is cropped for a phone), 600px (the top bar's links hide,
  everything is one column). A page must read as one column on a phone with nothing cut off or scrolling sideways.

## Pieces

**Top bar.** `--arena2`, 64px tall. The brand on the left (the helmet mark, 30px, then "Gladiator Bench" in Archivo
800 21px, stretch 118%), links in Inter 500 15px at 85% opacity on the right, one primary button at the end. Under
600px the links hide and only the brand and the button stay. Under 480px the wordmark drops to 16px and the mark to
26px (the button to 14px with 12px sides), so the brand and the button still share one row on a 360px phone.

**Site navigation.** Gladiator Bench is one site at three addresses: gladiatorbench.com (the home page),
ledger.gladiatorbench.com (Ledger) and race.gladiatorbench.com (the race runner: its own address and the build
page). Every page carries the same way around, so a visitor can always get home:

- The brand (helmet and "Gladiator Bench") in the top bar goes to `https://gladiatorbench.com/` (on the home page, to
  its own top).
- The top bar's links: **Home** (`https://gladiatorbench.com/`) and **Ledger** (`https://ledger.gladiatorbench.com/`)
  on every page that is not the home page, plus a page's own links where it has them (the home page's are its
  sections, with **Open Ledger** as its button). The page that is open is marked `aria-current="page"`.
- The footer repeats the way home and to Ledger, with the two repositories.
- A new page gets the same bar before it gets anything else, and a new section of the site is added to the bar on
  every page at once, so the site grows as one map, not page by page.

**Buttons.** 46px tall, 20px side padding, radius 10px, Inter 600, no wrapping, an optional 18px icon before the
label. Primary: sand with `--sand-ink`, lighter sand on hover. Secondary: a 2px white border at 45%, white text,
a 12% white fill on hover. On the home page buttons live on the arena; on a light band, a link (`--link`, 600) does the same job. A page that
needs buttons on a light band (an app, a form) fills its primary button with `--arena` and white text, and its quiet
one with a 1px `--arena` border and `--arena` text; in dark mode the fill is `#72c8cc` with `#0c1719` text. Groups
of buttons wrap with a 12px gap.

**Hero.** A gradient from `--arena2` to `--arena` (at 60%), white text, the h1 and lede on the left (1.5fr), a strip
of three figures on the right (1fr): tiles of white at 8% joined by 2px gaps, radius 14px, the number in sand, the
caption in `--arena-muted`. Under the text, the arena picture, framed at radius 18px.

**Cards.** `--bg`, 1px `--line` border, radius 18px, hidden overflow. A picture on top at 3:2 (`object-fit: cover`),
then a 20px body: h3, a `--muted` paragraph, and links in `--link` pinned to the bottom. An emphasised word in a
card is underlined in the orange lane colour (2px, offset 3px), not italic.

**Steps.** Cards with radius 16px and 22px padding: a 130px picture panel (`--panel`, radius 12px), the h3, the text.
Numbered lists use 24px round markers in `--arena` with white numbers.

**A match (the two lanes side by side).** A green `--win` panel, radius 18px, white text. Inside, the two sides as
tiles of white at 12% with a 5px top edge, blue for A on the left, orange for B on the right (right-aligned), "vs"
between them in Archivo 800. A tally is a row of small cells (14 by 22px, radius 3px) in the lane colours; a split
is one 30px bar, blue part first, orange the rest, with the counts in white Inter 700 14px.

**Pillars.** Four columns, each with a 2px `--ink` rule on top, a 40px icon, an h3 and `--muted` text.

**Closing band.** A picture on the left fading into the arena through a gradient (transparent at 40%, `#013440` at
94% from 58%), the invitation on the right: h2, text, and a list of tiles of white at 9%, radius 12px, with the key
words in sand. Under 900px the picture sits on top at 16:9 and the copy follows.

**Footer.** `--arena2`, 28px padding, text `#b9cccb` 15px, the brand at 18px on the left.

**Code.** A command block is `--panel` with a 1px `--line` border, radius 8px, 10 by 12px padding, JetBrains Mono
12.5px, wrapping (a card is narrow).

**Focus.** Every link and button shows a 3px focus ring 3px out, radius 6px: `--focus` on light bands,
`--arena-focus` on the arena.

## Pictures and drawings

- **Artwork** is the owner's own, painted in the arena's palette (teal, sand, bronze, with blue and orange as the
  two sides). It is served as progressive JPEG at quality about 80, at most 250 KB each (the home page's test checks
  this), card pictures about 900px wide. Every picture has its width and height set, so the page doesn't jump.
- **The hero** draws the two routes over the arena picture in the picture's own coordinates (SVG `viewBox` of the
  image), so they stay on the floor at any width. Labels are HTML on top, not text in the drawing, so they stay
  readable. On a phone the frame is cropped to the middle of the floor and a second copy of the drawing is used.
- **Icons** are small inline SVG symbols in one sprite at the top of the page: line icons in `currentColor` with
  one accent in a lane, verdict or seal colour. The mark is the helmet: sand with an orange crest.
- **Motion** is optional and switched off under `prefers-reduced-motion`.

## Rules every page keeps

- **Nothing loaded from anywhere else.** Fonts, pictures and styles come from the page's own address; no font
  service, no outside script. That is why a page copies `design/tokens.css` and the fonts in rather than linking to
  them on gladiatorbench.com.
- **No script unless the page needs one to work** (the Ledger page and the build page do; the home page does not).
- **One column on a phone**, nothing cut off, nothing scrolling sideways.
- **Blue is A and orange is B**, on every page.
- Links on a page go only to the project's own pages and repositories.

## Using it on another page

1. Copy `design/tokens.css` next to the page's stylesheet, and `website/fonts/` (fonts and licences) next to it.
2. Load `tokens.css` first, then the page's own styles, and replace the page's own colour and font variables with
   these. A page that has its own names (the Ledger page's `--accent`, `--surface`) maps them onto these rather than
   keeping a second palette.
3. Put the page's top bar and footer on the arena, with the brand mark, so every address reads as the same place.
4. Keep the page's own layout where it works; the look is the colours, the type, the shapes and the two lanes.
