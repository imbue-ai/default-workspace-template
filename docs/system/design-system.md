# The workspace design system

How the workspace's apps look, and how to build one that looks like them. The values live in code, and the code
is the spec: `system/libs/workspace_ui/src/tokens.css` holds every value, `base.css` names them as Tailwind
utilities, and `components/` builds the shared pieces from them. This page explains how to use them. The Style
Guide app shows all of it live, with a colour picker for trying a workspace colour.

The system covers the Workspace: the desktop, the shared library and every app in it. Imbue Studio itself (the
outer app) is out of scope. There is no dark mode.

## Principles

- **Roles, not components.** A token says what a value is for (`content-secondary`, `radius-lg`), never which
  component uses it.
- **One colour in, everything out.** The workspace colour is the primary. Six keys are computed from it, and every
  other colour is a fixed step on one shared lightness ladder.
- **Every `X-surface` and `X-content` pair is readable** (it meets its contrast target).
- **States are computed, never stored.** Hover and pressed move along the colour's own family; disabled and dimmed
  are opacities.
- **No two colours touch.** A ring or an edge replaces a border, or stands clear of it with a gap.
- **Few sizes, named by size.** A value outside the scales is a bug.

## Building with it

In an app on the shared library, style the markup with utilities. Tailwind's stock palettes and scales are switched
off, so a class that is off the system (`text-sm`, `bg-gray-100`, `rounded-2xl`, `shadow-md`) generates nothing.

| For | Use |
|---|---|
| Colour | the token names: `bg-surface-page`, `text-content-secondary`, `bg-primary-surface text-primary-content`, `border-default`, `border-selected`; states `hover:bg-neutral-hover active:bg-neutral-pressed` (and `primary-`, `accent-`, `danger-`, `inverse-` hover/pressed) |
| Text | a type role: `type-display`, `type-heading`, `type-title`, `type-label`, `type-body`, `type-control`, `type-caption`, `type-micro`, plus `type-literal` for keys, paths, URLs, IDs and code |
| Size | `h-control-md` (34), `h-control-sm` (28), `size-control-xs` (20), `h-row` (32), `min-h-touch` (44), `size-icon-sm/md/lg/xl` (12/14/16/20) |
| Spacing | any step on the 4px grid (`p-3`, `gap-4`), or a half-step where alignment needs one (`p-1.5`, `px-2.5`) |
| Shape | `rounded-xs` 4, `-sm` 6, `-md` 8, `-lg` 12, `-xl` 16, `-full`, `-squircle` (32%, app icons) |
| Depth | `shadow-raised` (things you press, cards), `shadow-overlay` (menus, dialogs, popovers, windows), `drop-shadow-legible` (content over imagery) |
| Motion | `duration-fast` 80 (a press), `-base` 120 (hover, colour), `-slow` 200 (appearing, leaving, moving), `-gesture` 300 (a deliberate gesture); `ease-out`, and `ease-emphasized` for things that travel across the screen |
| Layers | `z-content`, `z-floating` (above windows), `z-overlay` (modals, toasts), `z-popover` (menus), `z-tooltip`; small local numbers (1, 2, 3) inside a component |
| Focus | `focus-ring-edge` (anything with its own border: secondary buttons, fields), `focus-ring-gap` (anything filled or bare), `focus-ring-inside` (rows, segments) |
| Disabled, dimmed | `opacity-disabled` (40%); `opacity-dimmed` (70%) for something that works but isn't the active one |

Hand-written CSS is only for what utilities can't reach (vendor DOM, rendered markdown, keyframes). It reads tokens
with `var(--...)`, never a literal.

### Use the shared components

Before building a control, reach for the one in `system/libs/workspace_ui/src/components/`:

- `Button`: variants `primary`, `secondary`, `ghost`, `accent` (only the chat's send), `destructive`,
  `ghost-destructive`, `inverse`, `ghost-inverse`; options `sm`, `xs` (icon only), `icon`, `round`, `selected`,
  `pressed`, `readonly`, `block`.
- `inputClass({ mono, multiline, withAction })` for fields; `Dropdown`; `SegmentedControl`; `Checkbox`; `Switch`.
- `createMenu`, with rows `action`, `submenu`, `value`, `check`, `divider`, `section` (a sentence-case label) and
  `header` (the menu's subject, such as a person over their actions).
- `badgeClass(tone)`, with tones `neutral`, `success`, `warning` and `danger`, each on its subtle pair.
- `bannerClass` and `toastClass` (`notice.ts`): one component. A banner sits in the page on its tone's subtle
  pair; a toast floats on the inverse surface. `Toasts` stacks toasts.
- `page.ts`: the page column and `pageHeader`, `SECTION_HEADING_CLASS`, `LIST_ROW_CLASS`, `LINK_CLASS`,
  `CRUMB_LINK_CLASS`, `TOOLBAR_CLASS`, `statTile`, `emptyState` and `EMPTY_NOTE_CLASS`.
- `cardClass({ interactive })`, `Modal`, `NoticeDialog`, `CoachMark`, `hoverTooltipAttrs`, and `icon(name, { size })`,
  whose size is typed to the icon scale.

If something is repeated across apps and isn't here, add it to the library rather than to one app.

### Plain-HTML apps

A page built as plain HTML loads the page kit (`/_static/workspace_theme.css` and `.js`; see `themeable-apps.md`).
It reads the same tokens and fonts, and draws plain controls as the system's components: `<button data-variant="...">`,
text inputs, selects, checkboxes, and elements marked `data-part="tile"`, `"list-row"`, `"badge"` (with
`data-tone`), `"menu"`, `"menu-item"`, `"dialog"` and `"tooltip"`, plus the `.banner` and `.toast` classes and the
`type-*` classes. Style your own elements with `var(--...)` tokens.

## Type

| Role | Spec | For |
|---|---|---|
| `display` | 24/29 bold | the one big title on a page |
| `heading` | 20/24 bold | dialog and app page titles |
| `title` | 14/17 bold | card, tile, person and window-tile titles; desktop icon labels |
| `label` | 14/17 medium | field labels; section headers, in sentence case |
| `body` | 14/20 regular | all reading text, including menus, lists, dropdown options, the chat and empty states |
| `control` | mono 13/16 medium | buttons, segmented controls, window titles, taskbar entries |
| `caption` | 12/17 regular | helper text, statuses, tooltips, the tray bubble; badges at 12/14 (`leading-tight`); monograms at medium |
| `micro` | 10/12 regular | the resource gauge's labels, tags |
| literal | mono, at the size of its text | keys, paths, URLs, IDs, code |

Line height is a ratio, rounded to whole pixels: reading 1.4, tight 1.2. A role sets `--leading`, and the base
layer applies it. Weights are regular 400, medium 500 and bold 700; there is no 600. There is no letter-spacing.
The faces are ABC Diatype: Diatype for reading, Diatype Semi-Mono for controls and Diatype Mono for literal text.
The files are Imbue's, on imbue.com; every app serves them from its own origin at `/_static/fonts/`
(`workspace_themes.fonts`), fetching each from imbue.com the first time and keeping it under `data/.state/fonts/`.
A face that cannot be had falls back to the system's. imbue.com carries Diatype at regular and bold only, so the
medium label role draws at regular.

## Colour

`tokens.css` derives twelve steps per family (neutral, primary, accent, success, warning, danger) from six keys,
then names the roles: `primary-surface/-content`, `accent-surface/-content` (the send button, links),
`accent-tint-surface/-content` (your chat bubble), `X-surface/-content` and `X-subtle-surface/-content` for each
status and for neutral, `surface-page/-raised/-sunken/-overlay`, `content`, `content-secondary`, `content-faint`,
`inverse-surface/-content/-content-secondary`, `border-subtle/-default/-strong/-selected`, `fill-subtle`,
`fill-selected` and `scrim`.

- Coloured text on the page (a link, a red Delete, an error line) uses the solid colour, `X-surface`.
- The accent is the chat's own voice: the send button, your bubble, and links. Nothing else.
- Focus and selection use `border-selected`: the primary, never lighter than L 0.6.
- There are no status borders. Tinted things have no coloured edge; an invalid field's edge is `danger-surface`.

**The workspace colour.** The shell reads the colour Imbue Studio keeps for the workspace. Every app serves its keys
at `/_static/workspace_color.css`, computed by `workspace_themes.workspace_color`, a port of the spec's recipe. The
TypeScript port is `themes/workspaceColor.ts`, which the Style Guide's picker uses. Before a colour arrives, the
defaults in `tokens.css` are Imbue's own, Courage (#492222). A primary that couldn't carry readable text is moved to
the nearer readable lightness.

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

**Users' apps are not held to it yet.** The guidance for building and changing an app (build-app's frontend
defaults) does not require the system while it is compared against other approaches; the tokens, components and
page kit are there for any app that uses them. These checks never run in a workspace's test gate.

Code written against contract 1's names (`--c-*`, `text-primary`, `bg-surface`, ...) keeps working on a plain page
through the page kit's compatibility block, and the theming lint flags those names.
`uv run --no-sync workspace-themes rename-tokens <file>` renames a file once.

## Decided while bringing it in

The spec's open items, settled in code:

- **Scrim:** the dim layer behind a dialog or the lightbox is `scrim`, the ink at 40%. The spec had no token for it.
- **Shadows:** the spec's values, for now. A flatter Imbue theme would change them in the theme, not in the tokens.
- **Icon strokes:** 2px on the 24-unit grid, whatever the size; a glyph that asks for more (the menu's tick) sets
  its own `strokeWidth`.
- **Focus on a filled chosen segment:** inside, like every segment (`focus-ring-inside`).
