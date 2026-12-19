# AEGIS v3 - Frontend Design System

**Updated:** 2026-12-18 (minimal enterprise UI/UX redesign)  
**Scope:** `apps/web` (Next.js 16 App Router, React 19, TypeScript, Tailwind CSS, Recharts, D3, Lucide icons, Geist Sans/Mono). No new runtime dependencies were added.

## 1. Design principles

- Calm, minimal enterprise SaaS language with an original AEGIS identity.
- Whitespace, typography, alignment and subtle surface separation carry hierarchy; no neon, glows, glassmorphism or decorative illustrations in operational workspaces.
- Honest data: every metric, alert, case, event and chart comes from existing backend APIs; no fabricated analytics or historical trends. Unavailable/empty/stale/degraded states are explicit.
- Risk and model limitations stay visible next to the relevant metrics, with detailed lessons in expandable disclosure and Model governance.
- Light and Dark themes are designed independently with identical layout, features and readable charts; **System** follows the OS preference.
- WCAG 2.2 AA target: keyboard/focus states, labelled forms, semantic buttons/dialogs/tables, non-colour-only status (text + icon/dot), reduced-motion support.

## 2. Theme architecture and tokens

**Files:** `src/app/globals.css` (semantic CSS variables), `tailwind.config.ts` (Tailwind token mapping), `src/app/layout.tsx` (pre-paint theme script), `src/components/layout/ThemeSwitcher.tsx` (Light / Dark / System menu + persistence).

- Preferences: `light`, `dark`, `system` stored in `localStorage["aegis-theme"]`; default `system`.
- No theme flash: inline head script resolves the stored/system preference and sets `.dark` + `color-scheme` before first paint.
- System changes are listened to by `ThemeSwitcher` (`matchMedia('(prefers-color-scheme: dark)')`) and applied only while preference is `system`.
- Initial palette (HSL tokens in `:root` / `.dark`):

| Token | Light | Dark |
| :--- | :--- | :--- |
| Background | `#F8FAFC` (`210 40% 98%`) | `#0F172A` (`222 47% 11%`) |
| Surface / Card | `#FFFFFF` | `#172033` (`221 38% 15%`) |
| Elevated / Popover | `#FFFFFF` | `#1E293B` (`217 33% 17%`) |
| Primary | `#2563EB` (`221 83% 53%`) | `#60A5FA` (`213 94% 68%`) |
| Primary foreground | `#FFFFFF` | `#0F172A` |
| Primary text | `#0F172A` (`222 47% 11%`) | `#F1F5F9` (`210 40% 96%`) |
| Secondary text (muted) | `#64748B` (`215 16% 47%`) | `#94A3B8` (`215 20% 65%`) |
| Border | `#E2E8F0` (`214 32% 91%`) | `#334155` (`215 25% 27%`) |
| Hover surface | `#F1F5F9` | `#243247` (`216 33% 21%`) |
| Sidebar | `#FFFFFF` | `#141D30` (`221 40% 13%`) |
| Success / Warning / Danger / Info | `152 65% 32%` / `32 95% 38%` / `0 72% 46%` / `221 83% 50%` | `152 55% 55%` / `38 92% 62%` / `0 78% 66%` / `213 94% 70%` |
| Risk: Critical/High/Elevated/Moderate/Low/Abstain/Unknown | accessible light-theme values | brighter dark-theme values |
| Chart palette | `--chart-1..5`, `--chart-grid`, `--chart-axis` | separate dark values |

`hooks/useResolvedTheme.ts` also exports `CHART_COLORS[theme].risk` (risk tiers) and `CHART_COLORS[theme].severity` (alert severity) so Recharts `Bar`/`Pie` `Cell` fills stay theme-aware. Charts disable entry animation (`isAnimationActive={false}`) so full data is visible immediately and reduced-motion users see no motion.

Reusable classes consume these tokens (`bg-background`, `bg-card`, `bg-popover`, `bg-muted`, `bg-hover`, `border-border`, `text-foreground`, `text-muted-foreground`, `bg-primary`, risk tokens, etc.). Chart colours are exposed in `hooks/useResolvedTheme.ts` (`CHART_COLORS`) so SVG attributes in Recharts/D3 resolve correctly in both themes.

## 3. Typography and spacing

- **Geist Sans** via `next/font/local` for all UI text.
- **Geist Mono** reserved for identifiers, hashes, raw keys and technical details (`TechnicalDetails`, account/transaction IDs, code).
- Scale (Tailwind tokens): `2xs` 12px, `xs` 13px, `sm` 14px, `base` 15px; page titles `26–28px` (`PageHeader`); section/card titles `16px` (`CardTitle`/`ChartContainer`); KPI values `32px` (`StatCard`); body `13–15px`; minimum secondary text 12px (arbitrary `11px`/`10px` classes were replaced with `text-2xs`).
- 8px spacing system; cards use `rounded-xl` (10px base radius), controls `rounded-lg` (8px), pills `rounded-full`; subtle `shadow-xs` and borders only for meaningful separation.
- Small uppercase labels and decorative headings were removed from primary workflows; status pills use sentence/known status text with icon/dot.

## 4. Layout and navigation

- `src/app/(dashboard)/layout.tsx`: collapsible desktop sidebar (`264px` expanded / `76px` collapsed, preference persisted in `localStorage["aegis-sidebar-collapsed"]`), mobile slide-in drawer with backdrop/Escape/close, sticky `64px` topbar, compact risk-index notice, maximum content width `1600px`, responsive padding.
- Sidebar (`components/layout/Sidebar.tsx`): AEGIS brand mark + "Financial Crime Intelligence", grouped plain-language nav, active page highlighted by tinted surface + left accent bar + `aria-current="page"`, compact system status link, identity block with name/role/sign-out.
- Navigation groups (`lib/nav.ts`, existing routes preserved):
  - **Overview:** Dashboard, Live Monitoring
  - **Investigation:** Accounts, Transactions, Alerts, Cases, Graph
  - **Detection:** Live Scoring, Batch Scoring, Simulator, Models
  - **Management:** Data Import, Audit, System Health
- Topbar (`Navbar.tsx`): breadcrumb `AEGIS / <plain label>`, functional search / Quick Find (`Ctrl/⌘ K`), compact system readiness indicator, three-way ThemeSwitcher, profile menu (name, email, role, System health, Sign out). Redundant UTC clock, raw organization UUIDs and duplicate environment badges were removed from navigation chrome.
- Persistent risk notice (`RiskIndexDisclosure.tsx`): slim one-line notice with non-dismissable importance, expandable "How to read scores" disclosure and Model governance link; retains `role="note"` / accessible name required by tests.
- Demo/API-error banner (`ApiModeBanner.tsx`) keeps explicit synthetic-data disclosure and retry action.
- Deep-link conventions: `/graph?account=<id>` loads the one-hop graph for an account; `/accounts?search=<id|term>` seeds and syncs the account search box (used by Graph ? View account, Alert detail ? View account and the Quick Find fallback); `/cases?case_id=<id|case_number>` selects that case; Quick Find treats typed `ACC_*` values as account graph jumps and other free text as an account search.

## 5. Reusable component system (`src/components/ui`)

| Component | Purpose |
| :--- | :--- |
| `PageHeader` | 26–28px page title, optional badge, one-line context, right-aligned actions |
| `Button` | Primary/secondary/outline/ghost/destructive/link variants; sizes sm/default/lg/icon; loading state; focus ring |
| `Input` / `Select` | 40px accessible controls, token colours, focus rings. `Select` supports label/hint and `containerClassName` for wrapper sizing (pass width classes there, not on the inner select) |
| `SearchBar` | Search input with icon + accessible clear button |
| `StatusBadge` | Semantic status pill with icon/dot + text (raw status or plain-language label) |
| `RiskBadge` / `SeverityBadge` | Token-backed risk/alert pills; icon/dot + text + accessible title; `role=status` retained |
| `KpiCard` / `StatCard` / `StatGrid` | Large 32px tabular KPI value, label, context line, optional icon tile/trend |
| `Card` family | `rounded-xl`, subtle border/shadow; consistent header/content/footer spacing |
| `DataTable` / `Table` family | Accessible table primitives, 14px cells, 13px headers, 12px horizontal padding, hover/selected rows, keyboard-activatable rows, empty/loading states; tables scroll horizontally inside their card when a narrow viewport cannot fit every column |
| `ChartContainer` | Recharts wrapper with title/description/action and screen-reader summary |
| `Drawer` / `Dialog` | Accessible modal/slide-over with focus trap, restore, Escape/backdrop close, labelled/described ids. The Accounts risk-history drawer is a complementary right-side `<aside>` with backdrop, Escape close and a single header close button |
| `Tabs` | Accessible segmented tabs (`role=tablist/tab`, `aria-selected`) |
| `Tooltip` / `InfoHint` | Lightweight accessible contextual help (title + aria-label + visible focus/hover text) |
| `Toast` / `ToastProvider` / `useToast` | Non-blocking status notifications used by triage actions |
| `Timeline` | Vertical activity/risk/evidence timeline with semantic tones |
| `TechnicalDetails` | Collapsible raw technical metadata (`details`/`summary`, mono content) |
| `EmptyState` / `LoadingState` / `ErrorState` / `Skeleton` | Explicit empty, loading and actionable error states; filtered lists use filter-aware copy plus a reset action (e.g., Audit "No recorded audit events match the current search or outcome filter." with Reset filters) |
| `ThemeSwitcher` (`ThemeToggle` compatibility wrapper) | Light / Dark / System appearance menu |
| `PaginationFooter`, `QuickFindDialog`, `PermissionButton`, `PermissionHint`, `rbac` | Existing reusable shell/auth controls preserved and token-styled |

Import-specific reusable pieces: `components/import/ImportStepper.tsx` (guided 6-step progress) and `components/import/ImportDropzone.tsx` (drag/drop + status states), extracted from the former monolithic Data Import page.

## 6. Formatting and plain-language conventions

`src/lib/format.ts` centralizes `formatDateTime`, `formatTime`, `formatRelativeTime`, `formatNumber`, `formatPercent`, `formatIdentifier`, `formatStatusLabel`, and `formatAmount` (currency precision preserved). Existing `lib/utils.ts` exports remain for backwards compatibility.

Plain-language mappings used in UI copy: "Processing delay" (consumer lag), "Pending / processing" (outbox pending/processing), "Dead letters / failed", "Account" instead of "Entity aggregate", "Risk score (index)" / "Risk index" caveats instead of bare scores, "Detection source" instead of raw event type in primary text (raw type still available as mono caption/technical details), "System health" with human-readable service names.

## 7. Accessibility and responsive rules

- Skip visual clutter; all charts have accessible summary text; tables use `scope`, selected state and keyboard activation.
- Status never depends on colour alone: icon/dot + text labels are present; risk badges carry `aria-label`/`title`.
- Dialog/Sheet implements focus trap, initial focus, focus restore, Escape close and body-scroll lock.
- `prefers-reduced-motion` disables animations/transitions; focus-visible outlines and high-contrast ring tokens are used across controls.
- Responsive layout: grid collapses to single column on mobile; tables scroll horizontally inside their card (no page-level overflow); sidebar becomes a drawer; tabs and forms wrap; key pages verified at 360/390/768/1024/1366/1440/1920px in both themes.
