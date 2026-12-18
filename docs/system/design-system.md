# The workspace design system

How the workspace's apps look, and how to build one that looks like them. The values live in code, and the code
is the spec: `system/libs/workspace_ui/src/tokens.css` holds every value, `base.css` names them as Tailwind
utilities, and `components/` builds the shared pieces from them. This page explains how to use them. The Style
Guide app shows all of it live, with a colour picker for trying a workspace colour.

The system covers the Workspace: the desktop, the shared library and every app in it. Imbue Studio itself (the
outer app) is out of scope. There is no dark mode.

## Principles

- **Roles, not components.** A token says what a value is for (`content-subtle`, `radius-lg`), never which
  component uses it.
- **One colour in, everything out.** The workspace colour is the primary. Six keys are computed from it, and every
  other colour is a fixed step on one shared lightness ladder.
- **Every surface has its content colours, and each pair is readable** (it meets its contrast target).
- **States are computed, never stored.** Hover and pressed move along the colour's own family; disabled and dimmed
  are opacities.
- **No two colours touch.** A ring or an edge replaces a border, or stands clear of it with a gap.
- **Few sizes, named by size.** A value outside the scales is a bug.

## Building with it

In an app on the shared library, style the markup with utilities. Tailwind's stock palettes and scales are switched
off, so a class that is off the system (`text-sm`, `bg-gray-100`, `rounded-2xl`, `shadow-md`) generates nothing.

| For | Use |
|---|---|
| Colour | the token names: `bg-surface`, `text-content-subtle`, `bg-surface-primary-bold text-content-on-primary`, `border-border`, `outline-border-focused`; states `hover:bg-neutral-hover active:bg-neutral-pressed` (and `primary-`, `accent-`, `danger-`, `inverse-` hover/pressed) |
| Text | a type role: `type-display`, `type-heading`, `type-title`, `type-label`, `type-body`, `type-control`, `type-caption`, `type-caption-tight` (badges), `type-micro`, plus `type-literal` for keys, paths, URLs, IDs and code |
| Size | `h-control-md` (36), `h-control-sm` (28), `size-control-xs` (20), `h-control-row` (32), `min-h-control-touch` (44), `size-icon` (16, every interface icon), `size-icon-lg` (20) |
| Spacing | any step on the 4px grid (`p-3`, `gap-4`), or a half-step where alignment needs one (`p-1.5`, `px-2.5`) |
| Shape | `rounded-sm` 6 (badges, 20px controls), `-md` 8 (rows, thumbnails, tooltips, segments, 28px controls), `-lg` 12 (36px controls, windows, toasts), `-xl` 16 (cards, menus, dialogs), `-full`, `-squircle` (32%, app icons). A control's corner steps down with its height. The checkbox's 4px corner and a chat bubble's 4px tail corner are their own, outside the scale. |
| Depth | a shadow only where a thing is on a layer of its own: `shadow-raised` (a part above what is around it, such as a switch's knob; never a card or a tile, which sit on the page), `shadow-overlay` (menus, dialogs, popovers, windows), `drop-shadow-legible` (content over imagery) |
| Motion | `duration-fast` 80 (a press), `-base` 120 (hover, colour), `-slow` 200 (appearing, leaving, moving), `-gesture` 300 (a deliberate gesture); `ease-out`, and `ease-emphasized` for things that travel across the screen |
| Layers | `z-content`, `z-floating` (above windows), `z-overlay` (modals, the lightbox), `z-toast` (toasts, above an open dialog), `z-popover` (menus), `z-tooltip`; small local numbers (1, 2, 3) inside a component |
| Focus | `focus-ring-edge` (anything with its own border: secondary buttons, fields), `focus-ring-gap` (anything filled or bare), `focus-ring-inside` (rows, segments) |
| Disabled, dimmed | `opacity-disabled` (40%); `opacity-dimmed` (70%) for something that works but isn't the active one |
| Narrow layouts | `max-phone:` for a window or screen under 480 wide (`max-phone:hidden`); never a hand-written `max-[480px]:` |

Hand-written CSS is only for what utilities can't reach (vendor DOM, rendered markdown, keyframes). It reads tokens
with `var(--...)`, never a literal.

### Use the shared components

Before building a control, reach for the one in `system/libs/workspace_ui/src/components/`:

- `Button`: variants `primary`, `secondary`, `ghost`, `destructive`,
  `ghost-destructive`, `inverse`, the dark surface's `primary-inverse`, `secondary-inverse` and `ghost-inverse`, and
  `quiet` (words that act in a line of text: caption, no box or fill); options `sm`, `xs` (icon only), `touch` (44px; `"auto"` for 44px only inside a touch
  layout), `icon`, `iconStart: "<icon name>"` (the Button draws the icon before its label and tightens the left side) and `iconEnd` (the same after the label, on the right), `round`, `selected`, `pressed`, `readonly`, `block`, and `hoverTone: "danger"` for a ghost bin.
- `inputClass({ mono, multiline, withAction, inline })` for fields (`inline` is a name edited in its row, with
  `compact` for caption text and `fit` for a width of its own); `fieldShellClass({ invalid, touch, multiline, open })`
  with `BARE_INPUT_CLASS` for a field that holds a glyph or a button beside its input (`multiline` grows with its
  lines, `open` holds the focus ring); `FIELD_HELP_CLASS` and `FIELD_ERROR_CLASS` for the line under a field.
- `Dropdown` (options `sm`, `disabled`, `labelledBy`, `width`, `extra`), which replaces a native select; `SegmentedControl` (options
  `stretch`, `size`, a `disabled` segment); `Checkbox`; `Switch`.
- `createMenu`, with rows `action`, `submenu`, `value`, `check`, `divider`, `section` (a sentence-case label) and
  `header` (the menu's subject, such as a person over their actions). `menuRowClass({ selected, multiline, tall })` dresses
  a row of your own like the menu's (`tall` for two lines beside a tick).
- `badgeClass(tone)`, with tones `neutral`, `success`, `warning` and `danger`, each on its subtle pair;
  `countPillClass({ tone, size })` for a count on its own.
- `bannerClass(marker, tone, { compact, block, floating })` (`notice.ts`; `marker` is the element's own class
  name): a banner sits in the page on its tone's pair, the subtle one or, for
  `neutral-bold`, the inverse surface (`block` for one of several lines). `floating` lifts it onto the overlay
  shadow, and a toast is that: a floating `neutral-bold` banner, which also takes a hairline edge. `Toasts` stacks
  toasts.
- `page.ts`: the page column and `pageHeader`, `SECTION_HEADING_CLASS`, `listRowClass({ current })` (and
  `LIST_ROW_CLASS`), `LINK_CLASS`, `CRUMB_LINK_CLASS`, `TOOLBAR_CLASS`, `statTile`, `emptyState` and
  `EMPTY_NOTE_CLASS`.
- `breadcrumb(crumbs)`: the trail to a page, its last crumb the page itself; `{ trail: true }` is the way back
  alone, for a page whose title stands right under it.
- `cardClass({ interactive })`, and `tileClass({ selected, dashed, disabled })` for a tile picked from a set.
- `Avatar`: a person's picture, or their initials (`monogramOf`) on their own color; `shape`, `variant: "invited"`,
  `glyph`, `tooltip`. Its theme part is `person-avatar`; `avatar` is the workspace's own character.
- `statusDotClass(tone, { size, dashed })` for a still status dot; `activityDotClass` for the pulsing one, which
  holds still under reduced motion. A turning ring is the `spinner` class.
- `meter({ value, tone, fill, size, label, overflowVisible })`: how full something is; a null value is unknown.
- `disclosureChevron(expanded)` and `DISCLOSURE_TRIGGER_CLASS`: a row that opens what is under it;
  `disclosureChevron("auto")` turns from an open `<details>` or an `aria-expanded` ancestor, with no redraw.
- `ResizeHandle`: the dragged edge of a sidebar, with keyboard steps and a double-click reset.
- `popoverCardClass({ radius, edge })`, `popoverArrowClass(side, { edge })`, `popoverArrowStyle(side, offset, edge)`
  and `placePopover(...)`: a floating card that points at something (`edge: "selected"` is the 2px selected edge). The coach mark (`showCoachMark()`) is built on them.
- `Modal`, `makeNoticeDialog()`, `showCoachMark()` (`isCoachMarkUp()` says whether one is up, for a mark nobody asked for that should not take another's place), `hoverTooltipAttrs` (`{ wrap: "nowrap" }` keeps it on one line; `{ tone: "danger" }` gives it the danger banner's colours, for a failure or why something cannot be used; `tooltipClass(wrap)` is its skin, for a still copy that places itself, and `TOOLTIP_CLASS` the wrapping one), and `icon(name, { size })`, whose size is typed to the
  icon scale.

If something is repeated across apps and isn't here, add it to the library rather than to one app.

### Buttons on failures and dark surfaces

- **First primary, the rest secondary, nothing bare.** On every failure surface (a toast, a notice, the in-page
  failure state, a dark cover) the first button is primary and the rest are secondary. The surface orders them with
  the remedy most likely to work first: its own way out ("Try again", "Start") where it has one, else its first
  remedy. One row: a surface with several ways out passes the rest as `FailureState`'s `moreActions`. A toast's close, "See details" and a field's own controls are not remedies and keep their look.
- **On a dark surface** (anything drawn on the inverse surface: a toast, the Screen's cover, a Terminal's ending) the
  workspace colour may not read, so the pair is `primary-inverse` (a light fill in `content-inverse`) and
  `secondary-inverse` (an edge in `content-inverse-subtle`), the focus ring in `content-inverse`. The page kit draws
  the same as `data-variant="primary-inverse"` and `"secondary-inverse"`.
- `FailureState`, `mountFailureState` and `Toasts` apply the rule themselves (`failureButtonVariant` in the app
  contract); a surface that draws its own buttons follows it.
- **Toasts have a hairline edge** in `content-inverse-subtle` beside their shadow, so a toast stands off a dark surface
  under it, where the shadow does not show.

### Plain-HTML apps

A page built as plain HTML loads the page kit (`/_static/workspace_theme.css` and `.js`), which the app SDK serves
from the app's own origin (`register_shell_module_routes`), with the theme, workspace colour and fonts the kit loads
(`register_workspace_theme_routes`). An app the `build-app` skill makes starts that way.
It reads the same tokens and fonts, and draws plain controls as the system's components: `<button data-variant="...">`,
text inputs, selects, checkboxes, and elements marked `data-part="tile"`, `"list-row"`, `"badge"` (with
`data-tone`), `"menu"`, `"menu-item"`, `"dialog"` and `"tooltip"`, plus the `.banner` and `.toast` classes and the
`type-*` classes. Style your own elements with `var(--...)` tokens.

## Type

| Role | Spec | For |
|---|---|---|
| `display` | 24/29 bold | the one big title on a page |
| `heading` | 20/24 bold | dialog and app page titles |
| `title` | 14.5/17 bold | card, tile, person and window-tile titles; desktop icon labels |
| `label` | 14.5/17 medium | field labels; section headers, in sentence case |
| `body` | 14.5/20 regular | all reading text, including menus, lists, dropdown options, the chat and empty states |
| `control` | mono 14/17 medium | buttons, segmented controls, window titles, taskbar entries |
| `caption` | 13/18 regular | helper text, statuses, tooltips, the tray bubble; badges at 13/16 (`caption-tight`); monograms at medium |
| `micro` | 11/13 regular | the resource gauge's labels, tags |
| literal | mono, at the size of its text | keys, paths, URLs, IDs, code |

Each role is three tokens in Tailwind's shape: `--text-<role>` (the size), `--text-<role>--line-height` (the size
times 1.4 for reading or 1.2 for tight, rounded to whole pixels) and `--text-<role>--font-weight`; the face is
`--font-sans`, or `--font-control` for the control role. Weights are regular 400, medium 500 and bold 700; there is no 600. There is no letter-spacing.
The faces are ABC Diatype: Diatype for reading, Diatype Semi-Mono for controls and Diatype Mono for literal text.
The files are Imbue's, at imbue.com's fixed `/fonts/` addresses; the shell fetches them into `data/.state/fonts/`
when it starts, and every app serves them from there at its own origin, at `/_static/fonts/` (`workspace_themes.fonts`).
A face that cannot be had falls back to the system's.
Caslon Ionic, the brand's display face, is fetched and served the same way, outside the roles: the first run's
provider page sets its title in it, at 28/34 in the regular weight, as Imbue Studio's own first-run pages do.

## Colour

`tokens.css` derives twelve steps per family (`--color-neutral-1` ... `--color-danger-12`) from six keys
(`--color-key-*`), then names the roles layer first, each a `--color-*` variable and so a Tailwind colour:

- **Surfaces:** `surface` (the page), `surface-raised` (fields, cards), `surface-sunken` (code, an unfocused
  title bar, the other speaker's bubble), `surface-overlay`, `surface-inverse` (toasts, tooltips),
  `surface-selected`, `surface-primary-bold` (main actions), and for accent, success, warning, danger a pale
  `surface-<role>` and a solid `surface-<role>-bold`; `surface-neutral` for status-less badges and banners.
- **Sidebars** sit on `surface` like the page beside them, set off by a `border-border` edge; the current
  row in one takes `surface-selected`.
- **Content:** `content`, `content-subtle`, `content-subtlest`, `content-inverse`, `content-inverse-subtle`,
  `content-on-primary`, and per role `content-<role>` (that colour as text on the page) and `content-on-<role>`
  (text on its pale surface).
- **Borders:** `border`, `border-subtle`, `border-strong`, `border-selected`, `border-focused` (the focus ring),
  `border-danger` (an invalid field's edge and ring).
- `scrim`, the dim layer behind a dialog.

Which content goes on which surface: a pale `surface-<role>` takes `content-on-<role>`; every bold surface and
`surface-inverse` take `content-inverse`; `surface-primary-bold` takes `content-on-primary`; the base surfaces take
`content`, `content-subtle` and `content-subtlest`.

- Solid colours are step 9 of their family; only the primary is the user's exact colour.
- The accent is the chat's own voice: your bubble, mentions and links. Nothing else; the send button is primary.
- Focus and selection use `border-focused` / `border-selected`: the primary, never lighter than L 0.6.
- There are no status borders. Tinted things have no coloured edge; an invalid field's edge is `border-danger`.

**The workspace colour.** The shell reads the colour Imbue Studio keeps for the workspace. Every app serves its keys
at `/_static/workspace_color.css`, computed by `workspace_themes.workspace_color`, a port of the spec's recipe. The
TypeScript port is `themes/workspaceColor.ts`, which the Style Guide's picker uses. Before a colour arrives, the
defaults in `tokens.css` are Imbue's own, Courage (#492222). A primary that couldn't carry readable text is moved to
the nearer readable lightness. An accent that would read as a warning swaps hues with warning when warning has
leaned toward green; otherwise it turns just far enough to stay clear of the warm band and 30 degrees from warning and
danger. A grey primary (chroma under 0.02) gives grey neutrals, statuses that don't lean, and a fixed blue accent.

## Themes

A theme (theme contract 2, `workspace_themes.contract`) sets the system's tokens: colour roles, keys, type families
and weights, radii and shadows. Where a piece's look is a theming decision, it also gets a `--desk-*` hook whose
default is a system token: the window radius, title-bar height and surface, the taskbar, desktop icons, and the
radii of the tray bubble, toasts, Overview thumbnails and the phone's sheet and tiles. Spacing, motion and layout
constants aren't themeable.

`workspace_color = true` in a theme's `theme.toml` makes it take the workspace colour. A theme built on one that
does takes it too, unless it says otherwise. The default theme (id `standard`, shown as "Imbue") takes it; Classic
Mac and Windows 2000 set keys of their own.

A theme written for contract 1 is moved once, at boot (`workspace-themes migrate`). The migration reports any
colours it can't carry over unchanged.

## The two rules

**Studio's own apps follow the system strictly.** `system/scripts/workspace_scripts/check_design_system.py` and
`system/libs/workspace_ui/scripts/unknown_classes.mjs` run as their own step of the template's CI. They fail on any
raw colour, arbitrary look value, off-scale number, inline look style or unknown class in the shared library or a
built-in app. A value that is truly outside the system goes in `system/libs/workspace_ui/design-allowlist.json` with
its reason: app artwork, the terminal's palette, colours that encode data. "It was like that" isn't a reason.

**Users' apps are built on it by default, and never held to it.** A new app's page loads the page kit and declares
`[theming] mode = "tokens"`, and build-app's frontend defaults
(`.agents/shared/references/apps/frontend-choices.md`) teach the kit's controls and the tokens. When the user
asks for a look of their own, the agent gives it to them. These checks never run in a workspace's test gate.

A plain page written against contract 1's custom properties (`--c-*`) keeps working: the page kit's
stylesheet gives each old name its contract-2 value, and a theme's bundle does the same for the tokens the theme
declares, so a page that loads only the kit's script and sets its own look still follows a theme. The theming lint
flags those names. Contract 1's utilities (`text-primary`, ...) have no such stand-in and are renamed.
`uv run --no-sync workspace-themes rename-tokens <file>` renames a file once. Contract 1's `bg-surface` was white;
it becomes `bg-surface-raised`, since `bg-surface` is now the page.

## Decided while bringing it in

The spec's open items, settled in code:

- **Scrim:** the dim layer behind a dialog or the lightbox is `scrim`, the ink at 40%. The spec had no token for it.
- **Shadows:** the spec's values, for now. A flatter Imbue theme would change them in the theme, not in the tokens.
- **Icon strokes:** 2px on the 24-unit grid, whatever the size; a glyph that asks for more (the menu's tick) sets
  its own `strokeWidth`.
- **Focus on a filled chosen segment:** inside, like every segment (`focus-ring-inside`).
