---
name: AEGIS Console
description: Fail-closed AML and mule-detection console for analysts; an analyst's ledger, not a dashboard poster.
colors:
  ink-navy: "hsl(201 52% 17%)"
  on-ink: "hsl(0 0% 100%)"
  cool-paper: "hsl(220 16% 98%)"
  ledger-white: "hsl(0 0% 100%)"
  sidebar-paper: "hsl(220 16% 96.5%)"
  graphite-ink: "hsl(220 18% 11%)"
  slate-muted: "hsl(220 8% 38%)"
  muted-fill: "hsl(220 14% 95.5%)"
  accent-fill: "hsl(220 14% 94%)"
  hairline: "hsl(220 13% 89%)"
  input-stroke: "hsl(220 13% 84%)"
  focus-blue: "hsl(201 62% 38%)"
  link-blue: "hsl(201 62% 32%)"
  success: "hsl(152 60% 26%)"
  warning: "hsl(30 90% 32%)"
  danger: "hsl(0 68% 42%)"
  info: "hsl(205 76% 33%)"
  abstain: "hsl(215 22% 38%)"
  destructive: "hsl(0 66% 44%)"
  risk-critical: "hsl(0 70% 43%)"
  risk-high: "hsl(18 84% 40%)"
  risk-elevated: "hsl(34 92% 33%)"
  risk-moderate: "hsl(78 60% 28%)"
  risk-low: "hsl(155 62% 28%)"
  risk-abstain: "hsl(215 22% 40%)"
  risk-unknown: "hsl(220 8% 44%)"
  rail-bank: "hsl(205 72% 36%)"
  rail-xrpl: "hsl(172 58% 29%)"
  dark-ground: "hsl(222 14% 7%)"
  dark-panel: "hsl(222 13% 9.5%)"
  dark-sidebar: "hsl(222 15% 5.5%)"
  dark-ink: "hsl(220 14% 92%)"
  dark-primary: "hsl(210 20% 92%)"
  dark-muted-text: "hsl(220 9% 63%)"
  dark-hairline: "hsl(222 10% 17%)"
typography:
  headline:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 600
    lineHeight: "28px"
    letterSpacing: "-0.015em"
  figure:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "26px"
    fontWeight: 600
    lineHeight: "32px"
    letterSpacing: "-0.02em"
    fontFeature: "tnum"
  title:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: "20px"
    letterSpacing: "-0.006em"
  body:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  body-sm:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: "20px"
  label:
    fontFamily: "Geist, system-ui, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "16px"
  mono:
    fontFamily: "Geist Mono, ui-monospace, SFMono-Regular, monospace"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: "16px"
    fontFeature: "tnum"
rounded:
  sm: "2px"
  badge: "4px"
  md: "4px"
  lg: "6px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
  section: "24px"
  page-x-mobile: "16px"
  page-x-tablet: "24px"
  page-x-desktop: "32px"
components:
  button-primary:
    backgroundColor: "{colors.ink-navy}"
    textColor: "{colors.on-ink}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-outline:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.graphite-ink}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-outline-hover:
    backgroundColor: "{colors.muted-fill}"
  button-ghost:
    textColor: "{colors.graphite-ink}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-ghost-hover:
    backgroundColor: "{colors.accent-fill}"
  button-sm:
    typography: "{typography.body-sm}"
    padding: "0 12px"
    height: "32px"
  input:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.graphite-ink}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "36px"
  card:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.graphite-ink}"
    rounded: "{rounded.lg}"
    padding: "16px 20px 20px"
  stat-cell:
    backgroundColor: "{colors.ledger-white}"
    typography: "{typography.figure}"
    padding: "16px 20px"
  badge-state:
    typography: "{typography.label}"
    rounded: "{rounded.badge}"
    padding: "0 6px"
    height: "20px"
  nav-item:
    textColor: "{colors.slate-muted}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 10px"
    height: "32px"
  nav-item-active:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.graphite-ink}"
  tabs-list:
    backgroundColor: "{colors.muted-fill}"
    rounded: "{rounded.md}"
    height: "36px"
  tabs-trigger-active:
    backgroundColor: "{colors.ledger-white}"
    textColor: "{colors.graphite-ink}"
    typography: "{typography.body-sm}"
  table-head:
    textColor: "{colors.slate-muted}"
    typography: "{typography.label}"
    height: "36px"
    padding: "0 16px"
  table-cell:
    typography: "{typography.body}"
    height: "44px"
    padding: "8px 16px"
---

# Design System: AEGIS Console

## Overview

**Creative North Star: "The Analyst's Ledger"**

AEGIS is a working instrument for analysts who read rows, compare figures and sign off on decisions. The interface behaves like a well-kept ledger: a cool off-white ground, white panels drawn with hairlines, one ink-navy voice taken from the logo, and color spent only where it carries meaning (risk tier, state, failure). Density is high but calm: 13px body text, 44px table rows, 20px page titles. Nothing on screen is decorative; every badge, dot and mono string is data.

Light is the default theme and dark is a full mirror defined token by token under `.dark`, not an inversion filter. The saved choice lives in `localStorage` under `aegis-theme` and is applied by a pre-paint script so the page never flashes the wrong theme.

The build carries no gradients, glass, blur or glow. Depth comes from hairline borders and tonal steps between ground, sidebar and panel, with only faint ambient shadows.

**Key Characteristics:**
- Cool gray neutral family (hue 220) with a single ink-navy primary (hue 201).
- Color reserved for risk tiers, state and links; chrome stays neutral.
- Geist Sans for language, Geist Mono only for machine values.
- Hairline panels and a shared-frame KPI strip in place of separate icon-tile cards.
- 6px panel radius, 4px control radius, tabular numerals everywhere numbers align.
- Status words in sentence case, always paired with a dot or icon, never color alone.

## Colors

A restrained cool-gray ledger with one ink-navy accent, and a dedicated, text-safe semantic vocabulary for risk and state.

### Primary
- **Ink Navy** (`ink-navy`): the logo's ink. Primary buttons, the identity avatar and the solid default badge. In dark mode primary flips to a near-white ink (`dark-primary`) with dark text, so the primary button stays the highest-contrast object on screen.

### Neutral
- **Cool Paper** (`cool-paper`): the page ground and the sticky top bar.
- **Ledger White** (`ledger-white`): cards, KPI cells, inputs, outline buttons, the active nav item and popovers.
- **Sidebar Paper** (`sidebar-paper`): the fixed left rail, one tonal step below the ground; its border is `hsl(220 13% 88%)`.
- **Graphite Ink** (`graphite-ink`): primary text and headings.
- **Slate Muted** (`slate-muted`): descriptions, table headers, inactive nav, metadata.
- **Muted Fill / Accent Fill** (`muted-fill`, `accent-fill`): table header band (at 60%), tab tracks, hover fills.
- **Hairline** (`hairline`): every border, divider and the 1px gaps of StatGrid. Inputs use the slightly darker `input-stroke`.
- **Focus Blue / Link Blue** (`focus-blue`, `link-blue`): focus rings, text selection (ring at 22%), and inline text links. Links are the only blue text in the chrome.

### State and Risk (semantic only)
- **State vocabulary** (`success`, `warning`, `danger`, `info`, `abstain`): each is tuned to at least 4.5:1 as text on white. Used as text color, as a 1.5px status dot, or as a tinted badge (7% fill, 25% border).
- **Risk tiers** (`risk-critical`, `risk-high`, `risk-elevated`, `risk-moderate`, `risk-low`, `risk-abstain`, `risk-unknown`): map one-to-one to the backend RiskLevel plus fusion abstention. Rendered as 10% fill, 30% border (abstain 40%), tier-colored text and dot. Severity reuses these hues but is a separate scale (MEDIUM exists there, ELEVATED does not).
- **Rails** (`rail-bank`, `rail-xrpl`): identify the ingestion rail of a transaction or account.

### Named Rules
**The One Ink Rule.** Ink navy is the only brand color. Primary actions use it; nothing else does. A screen typically carries one or two primary buttons.

**The Color Is Evidence Rule.** Hue appears only to encode risk tier, state, rail or a link. Chrome, headings, icons and containers stay in the neutral family.

**The Mirror Rule.** Every token has a light and a `.dark` value. Dark state colors lighten (50-70% L) to stay text-safe on the near-black panel; never reuse light values in dark.

## Typography

**Body Font:** Geist (local variable font, `--font-aegis-sans`, fallback system-ui)
**Mono Font:** Geist Mono (local variable font, `--font-aegis-mono`, fallback ui-monospace)

**Character:** A neutral grotesque at small sizes with slight negative tracking on headings; Geist Mono marks anything a machine produced. Ligatures and contextual alternates are on (`rlig`, `calt`); tables and `.tabular` use tabular numerals.

### Hierarchy
- **Headline** (600, 20px / 28px, -0.015em): one page title per route in PageHeader, followed by a single 13px description line (max-width ~48rem).
- **Figure** (600, 26px / 32px, -0.02em, tabular): KPI values inside StatGrid only.
- **Title** (600, 14px / 20px, -0.006em): card titles and empty-state titles. Dialog titles step to 15px.
- **Body** (400, 13px / 20px): tables, navigation, breadcrumbs, descriptions.
- **Body small** (400-500, 12px / 20px): card descriptions, KPI labels and captions, banners, tab triggers, small buttons.
- **Label** (500, 11px / 16px): badges, table column headers, nav group headings, sidebar sub-lines. Sentence case, no tracking.
- **Mono** (400, 11px, tabular): identifiers, hashes, amounts, timestamps (`18:35:12 UTC`), enum keys (`ABSTAIN_HUMAN_REVIEW`), API paths, version, org id, keyboard hints.

### Named Rules
**The Machine Voice Rule.** Geist Mono is reserved for values a system emitted: IDs, hashes, amounts, timestamps, enum keys, paths. Prose, labels and headings are never mono.

**The Sentence Case Rule.** Status words, column headers, group headings and buttons are sentence case ("Not reported", "Demo data", "Critical"). Uppercase appears only when displaying a raw enum key, and then in mono.

## Layout

A fixed 240px left sidebar (`md` and up) beside a flexible main column. The main column stacks a sticky 56px top bar, optional full-width notice strips (demo banner, risk-index disclosure; 6px vertical padding, 12px text), then content in a centered container capped at 1440px with horizontal padding of 16px / 24px (`md`) / 32px (`lg`) and 24px top and bottom.

Pages open with PageHeader (title left, actions right, 20px bottom gap, stacked on mobile), then sections separated by 24px. Inside panels, the rhythm is 8px and 12px gaps with 6px for icon-to-text pairs. Card content is inset 20px horizontally. KPI strips run 2 columns on mobile and 4 at `lg`. Below `md` the sidebar becomes a drawer over a navy-tinted scrim (`hsl(220 30% 8% / 0.32)`, black 60% in dark), opened from a menu button in the top bar; top-bar items (clock, readiness label, org) progressively hide at `sm`, `lg`, `xl` and `2xl`.

## Elevation & Depth

Depth is structural, not atmospheric. Panels separate from the ground by a hairline border plus the faintest ambient shadow; the sidebar sits one tonal step below the ground. All shadows derive from `--shadow-color` (cool navy-gray in light, black in dark) at low alpha, so they read as a contact edge rather than lift.

### Shadow Vocabulary
- **Contact** (`shadow-xs`: `0 1px 2px 0 hsl(var(--shadow-color) / 0.05)`): cards, StatGrid, inputs, outline and primary buttons, active nav item.
- **Selected** (`shadow-sm`): the active tab trigger inside its track.
- **Overlay** (`shadow-xl`: `0 20px 48px -12px hsl(var(--shadow-color) / 0.22)`): dialogs and the slide-over sheet only.

### Named Rules
**The Hairline First Rule.** A border separates; a shadow only confirms contact. No panel at rest uses more than `shadow-xs`, and no surface uses gradient, blur, glow or glass.

## Shapes

Small, consistent corners. `--radius` is 6px: panels, cards, StatGrid and centered dialogs use 6px; buttons, inputs, tab tracks and nav items use 4px; badges use 4px; tab triggers 5px inside their track. Full rounding is limited to status dots (6px), the identity avatar and scrollbar thumbs. Borders are always 1px hairlines in the `hairline` token; selection states use a 1px ring rather than a heavier stroke.

## Components

### Buttons
Quiet, compact, ink-led.
- **Shape:** 4px corners; heights 36px default, 32px small, 40px large, 36px square icon.
- **Primary:** ink navy fill, white 14px medium text, 14px horizontal padding, contact shadow. Hover drops to 90% fill.
- **Outline:** white fill, `input-stroke` border, ink text; hover fills `muted-fill`. The default secondary action beside a primary.
- **Ghost / Secondary / Destructive / Link:** ghost is text-only with `accent-fill` hover; destructive uses the `destructive` red fill; link is `link-blue` text with 4px underline offset on hover.
- **Focus:** 2px `focus-blue` ring with 2px offset against the ground. Loading shows a 14px spinner at 70% opacity and disables the button.

### Badges and Status
- **Style:** 20px tall, 6px horizontal padding, 4px corners, 11px medium text, 1px border. State and risk variants use a tinted fill (7-10%) with matching text and border.
- **RiskBadge:** dot or tier icon plus sentence-case label, `role="status"` and a title carrying the tier description. Compact table variant shows the short code in mono.
- **SeverityBadge:** icon plus label; severity never conveyed by color alone.
- **Inline status:** a 6px dot plus a sentence-case word (top-bar readiness, sidebar pipeline health). Unknown states render as muted "Not reported" or "Unknown", never as healthy.

### Cards / Containers
- **Corner Style:** 6px.
- **Background:** `ledger-white` on `cool-paper`.
- **Shadow Strategy:** contact shadow only (see Elevation & Depth).
- **Border:** 1px hairline; card footers separate with a top hairline.
- **Internal Padding:** header 20px sides, 16px top, 12px bottom; content 20px sides and bottom.

### StatGrid (signature component)
The KPI strip is one bordered 6px panel split into cells by 1px hairline gaps (the grid background is the border color showing through). Each cell: 12px muted label, 26px tabular figure, 12px muted description, optional tinted badge. No icon tiles, no per-cell cards, no colored figures; trend text alone may take `success` or `danger`.

### Inputs / Fields
- **Style:** 36px high, white fill, 1px `input-stroke`, 4px corners, 12px padding (36px left with a leading icon), contact shadow.
- **Hover / Focus:** hover darkens the border to muted at 40%; focus sets the border to `focus-blue` with a 3px ring at 15% alpha (inputs opt out of the global outline).
- **Error / Disabled:** `aria-invalid` sets a `danger` border; disabled drops to 50% opacity.

### Tables
13px text with tabular numerals. Header band on `muted-fill` at 60%, 36px tall, 11px medium muted labels. Rows 44px with 16px cell padding, hairline dividers at 70%, hover fills `muted-fill` at 50%; selected rows use `accent-fill`.

### Tabs
A 36px segmented track on `muted-fill` with a hairline border and 2px inset; the active trigger becomes a white 5px-radius chip with `shadow-sm`; inactive triggers are muted text that darkens on hover.

### Dialogs
Right slide-over (full height, max 448px, left hairline) by default, centered 6px-radius modal as an option. `popover` surface, `shadow-xl`, scrim `hsl(220 30% 8% / 0.32)`. Header and footer split by hairlines; footer on `muted-fill` at 40%. Enter motion: 140ms fade for the scrim, 180ms 4px rise plus 0.985 scale for the panel, both on `cubic-bezier(0.16, 1, 0.3, 1)`. Focus is trapped and restored; Escape closes.

### Navigation
- **Sidebar:** 240px fixed rail on `sidebar-paper`. Brand row 56px with the AEGIS mark (28px) and wordmark. Groups headed by 11px muted sentence-case labels; items are 32px rows, 13px text, 16px icons at 1.75 stroke. Active item is a white chip with a 1px hairline ring and contact shadow, full-ink text and icon; inactive items are muted with `accent-fill` hover. Footer holds pipeline status and the identity block (ink-navy initials avatar, name, role and mono org).
- **Top bar:** sticky 56px on `cool-paper` with a bottom hairline. Breadcrumb (`AEGIS / Page`), an explicit environment badge ("Demo data" warning-tinted, "Live" neutral), a quick-find field with a mono `Ctrl K` hint, a mono UTC clock, readiness dot and theme toggle.

### Empty States and Skeletons
Centered 40px-padded block: optional 36px bordered icon square on `muted-fill`, 14px title, 12px description (max ~24rem), optional small outline button. Skeletons hold the exact final size of the value they replace.

### Logo
The AEGIS mark and lockup ship as transparent PNGs: navy ink (`aegis-mark-t.png`, `aegis-logo-t.png`) in light, light ink (`*-dark.png`) in dark, swapped by the `.dark` class. Never recolor or place the mark on a tinted tile.

## Do's and Don'ts

### Do:
- **Do** keep ink navy for primary actions only and let every other color encode risk, state, rail or a link.
- **Do** pair every status color with a word and a dot or icon, in sentence case.
- **Do** set identifiers, hashes, amounts, timestamps and enum keys in Geist Mono with tabular numerals; keep all other text in Geist Sans.
- **Do** group KPIs in one StatGrid with 1px hairline dividers and 26px tabular figures.
- **Do** render unknown or missing values as explicit "Not reported" text in muted color, never as zero or healthy.
- **Do** define every new color as an HSL variable in both `:root` and `.dark`, and verify text-safe contrast (4.5:1) in both.
- **Do** keep panel radius at 6px, controls at 4px, and borders at 1px hairline.

### Don't:
- **Don't** use gradients, backdrop blur, glows or glass surfaces anywhere.
- **Don't** build KPI cards with colored icon tiles or give each metric its own floating card.
- **Don't** use uppercase or letter-spaced labels above headings; group and column labels are 11px sentence case.
- **Don't** add a second brand hue or tint headings, icons or containers with risk colors for decoration.
- **Don't** raise resting panels above `shadow-xs`; `shadow-xl` belongs to dialogs only.
- **Don't** convey risk or severity by color alone.
- **Don't** use mono for prose, labels or headings.
