---
name: create-theme
description: Use when the user wants a new look for their workspace -- a theme made from a description ("make it look like BeOS", "a dark solarized theme"), a picture, or an existing theme to start from. Makes the theme's colors, type, window chrome, and part styles. For its app icons, use make-theme-icon.
metadata:
  author: imbue
---

# Making a workspace theme

A theme is a folder of CSS and a `theme.toml`, with no script in it. It sets the workspace's
design tokens (colors, type, radii, metrics), styles the interface's **parts** (buttons, fields,
menus, title bars, windows, ...), arranges the title bar's controls, and says how its icons
look. Every app built from the shared components wears it with no work of its own. The
contract is theme contract 2. Its tokens are the design system's
(`system/libs/workspace_ui/src/tokens.css`, explained in `docs/system/design-system.md`), and
the validator's list of them is `system/libs/workspace_themes/src/workspace_themes/contract.py`.
Its parts and rules are sections 3 and 4 of
`docs/system/blueprint/workspace-themes/plan-workspace-themes.md`; read those before writing
any CSS, but not that plan's token list (section 4.1), which is contract 1's old names.

The built-in themes under `system/themes/` are the worked examples: `standard` (the default
look, almost empty), `mac-classic`, and `windows-2000` (both built on a vendored CSS library).
Themes made here go in `themes/<id>/` at the repo root, and are committed like any creation.

Run every command from the repo root.

## 1. Settle the look

From the user's description or picture, decide, before writing anything:

- the palette: the page surface and the raised, sunken and overlay surfaces, text, borders, the
  primary, the accent, and success, warning and danger -- as the colour roles name them
  (`--color-surface*`, `--color-content*`, `--color-border*`; `docs/system/design-system.md`);
- the type: body face (`--font-sans`), control face (buttons, menus, `--font-control`), mono
  face (`--font-mono`); only faces the user's
  machine has, or a font file shipped in the theme's `fonts/` under a license that allows it;
- the shape: corner radii, borders, bevels or shadows, how a pressed button looks;
- the title bar: which controls sit left and right, and whether the title is centred;
- the icons: what an icon would look like in this style, for step 7 if the user wants them.

For a look the user named after a real system, ask nothing more: draw on what that system
looked like. Ask only when the description leaves the look genuinely open.

## 2. Lay out the folder

```bash
uv run --no-sync workspace-themes new <id> --name "<Name>" --description "<one sentence>" --base <base>
```

`<id>` is lowercase with hyphens. Start from `standard` unless the new theme is a variation on
another (a dark Windows 2000 is `--base windows-2000`); a theme inherits every token, part
style, chrome setting, and icon its base has, and sets only what differs.

## 3. Write it

- **`tokens.css`**: the tokens under `:root`. Only contract tokens (the names in
  `tokens.css` of the shared library, which `contract.py` lists), plus private
  ones named `--theme-*` for values the part styles share. Metric tokens stay inside their
  ranges. A part's rule in `parts.css` may set a token too, for what is drawn inside that part:
  a selection filled in the primary sets `--color-surface-primary-bold` to a colour that shows on it, as both
  retro themes do in a selected row. The tokens are the design system's (theme contract 2,
  `docs/system/design-system.md`): colour roles, the six colour keys, type families and
  weights, radii and shadows. A theme with a palette of its own sets the keys too
  (`--color-key-neutral`, `--color-key-primary`, ... with their `-c`, `-h` and `-l` numbers), so the
  computed hover and pressed states take its hues; Classic Mac and Windows 2000 show how.
- **`parts.css`**: the part styles, selected only as `[data-part="..."]`, combined with the
  parts' own attributes (`data-variant`, `data-focused`, `data-control`, ... as section 4.2
  lists them), `aria-*`, pseudo-classes, and `:root[data-ui-theme]`,
  `[data-touch]`, `[data-phone]`. Never a class, an id, or `style`. Every part name is in the
  contract's list (section 4.2). No `@import`, no remote `url()`.
- **Files the styles use** (a wallpaper, a font, a texture) go in `assets/` or `fonts/` and are
  named relative to the style file, in a token as anywhere else:
  `--desk-default-wallpaper: url("assets/bubbles.svg")`. No need for a `data:` URI.
- **`theme.toml`**: `workspace_color = true` to take the workspace colour (the colour picked for
  the workspace in Imbue Studio) as the primary, `false` for a palette of its own; a theme
  inherits its base's choice when it says nothing. Add `[chrome]` (section 4.3) when the
  controls move. Leave `[icons]` out:
  the theme wears its base's icons until the user asks for its own (step 6).
- **`apps/<app>.css`**, optional: styles for parts an app declares in its `app.toml`
  (`[theming] mode = "parts"`; chat declares `chat.user-message`, `chat.composer`,
  `chat.tool-call`). List each such app by its name under `[styles] apps` (`apps = ["chat"]`).
  Every overlay is loaded on every app's page, so each of its selectors names one of its own
  app's parts (`[data-part="chat.composer"] [data-part="button"]`, not `[data-part="button"]`),
  and an `@keyframes` or `@font-face` it needs goes in the theme's own style files instead.
- **A CSS library**, when one exists for the look (98.css, 7.css, XP.css, ...): vendor it
  rather than redraw it. Write `vendor/<library>.vendor.json` -- the pinned source and its
  sha256, and a `selectorMap` from the library's classes to parts -- then run
  `node libs/workspace_themes/scripts/vendor-css-library.mjs ../themes/<id>/vendor/<library>.vendor.json`
  from `system/` (after `npm ci` there). The built-in themes'
  `system/themes/*/vendor/*.vendor.json` are the examples. Record the library under
  `[[attribution]]` with its license file.

## 4. Check it

```bash
uv run --no-sync workspace-themes validate <id>
```

It prints `ok` or every problem with its file. Fix each, and run it again until it is clean. A
theme with a problem is listed in the theme chooser as unavailable and cannot be chosen.

## 5. Judge it in the gallery

The shell serves `/theme-gallery?theme=<id>`: every part in every state, a focused and a
background window's chrome, a dialog, a menu, fields, buttons, tiles, list rows, and every
app's icon. Load it with Playwright (privately, not as a window on the user's screen),
screenshot it, and look hard: text that does not contrast with its surface, a control that
does not look pressable, a title bar whose controls collide, a field you cannot see the edge
of. Fix what reads badly and look again. The page lists any problem with the theme at its top.

The gallery lays each window over a stand-in page, as a live window is laid over its app: a
theme that paints a window's frame or content hides that page there, and would hide the app.

## 6. Show the user, and ask about icons

Tell the user the theme is ready, and how to try it: right-click an empty spot on the desktop
and choose **Change theme...** (on a computer; the phone layout has no theme chooser). The
chooser previews a theme live before they keep it, and can put it on one desktop or, with
**Make this the workspace default**, make it the default every desktop without a theme of its
own wears.
Do not switch their desktop to it yourself unless they asked you to.

Tell them, in the same message, what the theme reaches on its own and what it does not:

- The desktop, the windows, and the built-in apps wear it at once.
- An app they built takes the theme only once its theming is enabled: **Theming > Enable
  theming** in that app's window menu, which has the app rewritten to follow every theme
  (`docs/system/themeable-apps.md`). After that, **Theming > On / Off** in the same menu turns it
  on and off.
- An app keeps its standard icon under the theme unless an icon is drawn for it in this theme,
  which is asked about next.

Then ask about icons, in one message, with both questions in it. Start from what icons are:
"Apps can use their standard theme icon in any theme, or each app can have a new icon drawn for
each theme." Until an app has one drawn, the theme wears its base's icon for it: the standard one,
or that of the theme it builds on. Then ask:

- **The apps they have now:** should each app without an icon in this theme get one drawn,
  in the background?
- **Apps they build later:** should every new app also get an icon drawn in this theme? Say
  plainly that this makes each new app cost more and take longer to finish.

Make the icons for the apps they have (step 7) only when they say yes to the first. When they say
yes to the second, add this line to the end of `AGENTS.md`, with the theme's id, and commit it:

```markdown
- When you build a new app, also draw its icon for the `<id>` workspace theme with the `make-theme-icon` skill, in the background once the app works, so the user does not wait for it (they asked for this when they made the theme).
```

That line is the only thing that ever tells app building about a theme; without it, a new app
uses its standard icon under every theme. Take it out again if they change their mind or the
theme is removed.

## 7. Make the icons, when the user wants them

First give the theme icons of its own: write `icons/guide.md` (as the built-in themes do: canvas
and palette, outline, view and light, what one object per app looks like, what to avoid, and which
reference icons show the style), add `[icons]` (section 6.1) to `theme.toml`, and draw
`icons/app.<format>`, the generic program icon, at once, in the foreground, with the
`make-theme-icon` skill, installed with `--app app`. A theme with `[icons]` is unavailable until it
has that icon, and a desktop wearing it shows the standard look meanwhile. Run step 4's check
again.

Then every app in the workspace, built-in and user-made, needs one. Until an app has one, the shell
derives one from the app's standard icon (`derive` in `[icons]`), a stopgap rather than the theme's
look.

```bash
uv run --no-sync workspace-themes icon missing <id>
```

names the apps still without one. Make each with the `make-theme-icon` skill, in the background
(the `launch-task` skill) when there are more than one or two (a background agent installs into the
live workspace, as that skill says, and names the icons it put in `themes/<id>/icons/`; commit them
with the theme once they land), and tell the user they show up as each lands. The icons are done
when the command prints `every theme has an icon for every app`.
