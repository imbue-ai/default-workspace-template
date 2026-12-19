# System Interface frontend style guide

Project-specific style guide for the workspace frontends: `system/apps/system_interface/frontend` (the web
workspace UI: TypeScript + Vite + Tailwind v4 + mithril). Read it
alongside the base `docs/system/style_guide.md` (which covers Python/backend
conventions and does not cover the frontend). This file governs how the CSS is
written; **what** it may say (the tokens, the type roles, the shared components)
is the design system, `docs/system/design-system.md`, which is the source of
truth wherever the two overlap.

Styling lives in the markup as Tailwind utilities. The tokens are in
`system/libs/workspace_ui/src/tokens.css`, the shared `base.css` beside it
exposes them as utilities, and each app's `src/style.css` (which imports it)
holds a small set of escape hatches, not a stylesheet of component classes. This
guide governs every frontend of the npm workspace: the library, the shell, and
the apps.

---

## Where styling goes

**Utilities in the markup are the default.** A view styles its own elements with
Tailwind utility classes in its `m(...)` class strings — layout, spacing, color,
type, borders, states (`hover:`, `focus-visible:`, `disabled:`) included. Do not
add a new `.feature-*` class to an app's `style.css` for something a utility string can
say at the call site.

- **Colors** are the token names, layer first: `bg-surface`, `bg-surface-raised`,
  `text-content`, `text-content-subtle`, `text-content-subtlest`,
  `border-border`, `text-content-accent`, `bg-surface-danger-bold`, and the
  state fills `hover:bg-neutral-hover active:bg-neutral-pressed`. Hand-written
  CSS reads the same tokens (`var(--color-content-accent)`), never a hex.
  - One name per token, with no aliases. Design work imported from elsewhere
    gets translated into these names on the way in, not registered under its own.
    Tailwind v4 emits nothing for an unknown utility, so a stray name fails
    silently in the browser; `system/libs/workspace_ui/scripts/unknown_classes.mjs`
    catches it.
- **Type roles** are the `type-*` utilities (`type-display`, `type-heading`,
  `type-title`, `type-label`, `type-body`, `type-control`, `type-caption`,
  `type-caption-tight` for badges, `type-micro`, and `type-literal` for keys,
  paths and code). Use a role; never hand-set a font size.
- **Spacing** uses the stock scale (`p-N`/`gap-N`/`m-N`; 4px per step), with a
  half-step where alignment needs one. Sizes are the named ones
  (`h-control-md`, `h-control-sm`, `size-icon`); an arbitrary pixel value
  (`h-[34px]`) fails the design check.
- **Radius/elevation**: `rounded-sm/md/lg/xl` (6/8/12/16) and `shadow-raised` /
  `shadow-overlay`, the latter only for a thing on a layer of its own.

**Shared, reusable primitives live in the library's `src/components/`**
(`system/libs/workspace_ui`); feature screens and feature-specific helpers stay
in the owning app's `src/views/`. A primitive is a generic building block
with no feature knowledge (the Button and Modal components, the input/badge
recipes, the tooltip mechanism, the icon set); when a look starts being reused
across features, it belongs here. `docs/system/design-system.md` lists them all
with their options.

- **Buttons are the `Button` component** in the library's `src/components/Button.ts`:
  `m(Button, {variant, sm, xs, touch, icon, iconStart, iconEnd, round, selected,
pressed, readonly, block, extra, ...attrs}, children)` renders a real
  `<button type="button">`, applies the shared recipe, and passes through every
  attr it doesn't consume (`onclick`, `disabled`, `aria-*`, `oncreate`, ...). A
  caller's `class` never passes through — additive utilities/markers go in
  `extra`. The class recipe (`buttonClass()`) is exported from the same file for
  the rare place a component can't go: an element that must stay a real anchor
  (the login modal's OAuth link) or DOM built outside mithril (the lightbox). A
  dialog's confirming action is `variant: "primary"`; a lone dismiss/cancel
  keeps the `secondary` default; a destructive confirm is `"destructive"` (ghost
  form: `"ghost-destructive"`); words that act in a line of text are `"quiet"`.
- **Other shared recipes** (a look used by more than one file) live one file
  per primitive under the library's `src/components/`: `inputClass()` and
  `fieldShellClass()` in `Input.ts`, `badgeClass()` in `Badge.ts`, `cardClass()`
  in `Card.ts`, `bannerClass()` in `notice.ts`, the page patterns in `page.ts`,
  and the `MODAL_*_CLASS` shell beside the Modal component in `Modal.ts`.
  Feature-local sharing is an exported constant next to the owning view. Extend
  these rather than hand-rolling a lookalike.

**Keep the semantic class names as bare markers.** Every element keeps a
readable identity class (`queued-header`, `subagent-card--done`, `btn`,
`btn--primary`, `modal-card`, …) at the front of its class string. Markers carry
no styling; they are hooks for the vitest suites, the Python e2e tests, JS
queries, and the inspector. Never drop one without checking all three.

**The scanner must see every utility literally.** Each app's `style.css` uses
`source(none)` + `@source` over its own sources and the library's, and the scanner cannot evaluate code:
never build a utility name by string interpolation (markers are fine to
interpolate). If a utility genuinely cannot appear as a contiguous literal,
safelist it with `@source inline("...")`.

## What still belongs in a stylesheet

- **Tokens**: the token table (the library's `tokens.css`), and the `@theme`
  blocks and `type-*` `@utility` roles that expose it (the library's `base.css`;
  the rest below in the owning app's `src/style.css`).
- **Vendor DOM you don't render**: xterm, scrollbars.
- **Rendered content you don't render per-element**: markdown output
  (`.markdown-content …`), where classes can't be attached per element.
- **Pseudo-element/keyframe machines**: `@keyframes`, the `.spinner` — where
  the drawing lives in `::before/::after` or animation state.
- **Contextual rules over shared markup**: where markup renders in a context
  that cannot attach classes to it — e.g. the `.modal-card
  button[aria-pressed]` feedback over the settings pickers' inline-styled
  cells. Where the shared markup is an exported class constant instead (the
  user bubble recipes in `user-message-display.ts`), compose the constant
  rather than writing a contextual rule.
- **Cascade-critical overrides**: hand-written (unlayered) CSS beats utilities
  (which live in `@layer utilities`). An override of an unlayered rule must
  itself be CSS — a utility cannot win that fight. When migrating a rule to
  utilities, check what it overrides and what overrides it.

Whatever is hand-written reads tokens with `var(--...)`, never a literal.

## Nothing repaints while the shell sits still

The shell stays on screen around every app, so anything in it that is redrawn
on every frame is redrawn for as long as the workspace is open. Each such frame
re-rasterizes tiles of the page from the browser's tile memory, which every
app in the shell's page shares; where that runs short, the layer that must be
redrawn is starved and flickers. It also costs CPU in the page's renderer and
the GPU process for as long as it runs.

So, in the shell and in what it draws from the library, something that keeps
moving moves only in ways the compositor can run without repainting:

- **An endless animation animates `transform` or `opacity`**, nothing else: a
  spinner turns, a dot pulses. Never an endless animation of a colour, a
  gradient's angle or position, a size, or a custom property a paint reads.
  To turn a gradient, turn a layer that carries it (the tour's outline,
  `.tour-sheet`).
- **A drawing that changes every frame is a `<canvas>`**, as the imbue
  character is, never DOM or SVG rewritten every frame. A canvas is a layer of
  its own, drawn outside the tile memory.
- **Something out of sight holds still**: a component kept mounted but hidden
  stops its loop (`ImbueCharacter`'s `isShown`).

Motion that ends (a hover, a press, a window travelling, a card sliding in) is
not what this is about. The browser test
`test_the_still_shell_rasterizes_nothing_frame_after_frame` in
`imbue/system_interface/test_e2e.py` counts the tiles the compositor rasterizes
while the shell sits still, with the character as the avatar, idle and while
an agent works, and with the tour's card and ring up; a new thing that stays on
screen is staged there too.

## What is enforced, and for whom

**The template's own apps are held to the design system.** The design check
(`system/scripts/workspace_scripts/check_design_system.py` and
`system/libs/workspace_ui/scripts/unknown_classes.mjs`) runs as its own step of
the template's CI and fails on a raw colour, an arbitrary look value, an
off-scale number, an inline look style, or a class the shared stylesheet
generates nothing for. A value that is truly outside the system goes in
`system/libs/workspace_ui/design-allowlist.json` with its reason.

**A user's own interface defers to the user.** If the user wants their
interface restyled to their own taste — including something bold, unique, and
nothing like the shipped default — build exactly that. Don't hold back and don't
"correct" it back toward tokens. The design check never runs in a workspace's
test gate.

### Review what you changed

Adopting a token or a shared primitive can shift a value slightly — a control
picking up the primitive's size, say. That's expected and fine; the goal is a
consistent system, not a pixel-identical one. Just make the change deliberately:
review the diff — and, for a visible change, the running UI — to confirm you
changed only what you intended.
