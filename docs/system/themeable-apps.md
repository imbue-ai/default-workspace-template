# Making an app themeable

The user can dress the workspace in a theme (**Change theme...** on the desktop's right-click
menu): the standard look, Classic Mac, Windows 2000, or one they made. A themeable app wears it
the way the workspace's own apps do: its page loads the page kit, which puts the theme's
stylesheet on the page and follows the theme the shell names. The user turns an app's theming
on and off from its window menu (Theming, On or Off); while it is off, the shell names the
standard theme to that app's pages, which puts nothing on them. The design is
`docs/system/blueprint/workspace-themes/plan-workspace-themes.md`, section 5.3.

An app the `build-app` skill makes today is built on the design system from the start
(`[theming] mode = "tokens"`, the whole page kit loaded): every theme reaches it already. This page
is for an app with a look of its own, made before that or given one at the user's request.

Making an app themeable means writing its look so every theme reaches it, while it keeps the look
it has today when theming is off. A literal color or font the app sets is one no theme can change.

## Mark the app themeable

Add to the app's `app.toml`:

```toml
[theming]
mode = "outside"
```

That is what gives its Theming submenu On and Off. Without it the submenu offers Enable theming
instead, and the shell treats the app as not wearing the theme.

## Serve the page kit and the themes from the app's own origin

The page reaches both on its own origin, never the shell's:

- `/_static/workspace_theme.js`, the page kit's script, which the shell builds. An app on the
  app SDK already serves it: `register_shell_module_routes(app)` from
  `imbue.app_sdk.shell_modules` fetches the page kit from the shell beside the app contract.
- `/_static/themes/`, `/_static/workspace_color.css` and `/_static/fonts/`, the theme files,
  colour and fonts the kit loads: an app the `build-app` skill made already serves them. Any
  other app calls `register_workspace_theme_routes(app)` from `imbue.app_sdk.workspace_theme`,
  and adds `**WORKSPACE_THEME_ROUTE_TABLE` from the same module to its `ROUTE_TABLE`.

Then load the kit in the page's `<head>`, after the app's own stylesheet:

```html
<script src="/_static/workspace_theme.js"></script>
```

Load only the script, not the kit's `workspace_theme.css`: that stylesheet gives the page the
workspace's standard look in place of the app's own.

## Put the app's own look in a cascade layer

Wrap the app's stylesheet in a layer:

```css
@layer app {
  /* everything the app's stylesheet held */
}
```

A theme's rules are unlayered, so wherever a theme sets something it beats the app, whatever the
selectors' weight, and everywhere else the app's own look stays. With theming off there is no
theme on the page, and the app looks as it always did.

## Take every color, font, radius, and shadow from a token

Replace each literal in the app's CSS, markup, and scripts with the matching token, written with
today's value as the fallback, so the app looks as it does now when no theme is on the page:

```css
.card { background: var(--color-surface-raised, #ffffff); color: var(--color-content, #25211a); }
```

The tokens are the design system's (`docs/system/design-system.md`; values in
`system/libs/workspace_ui/src/tokens.css`):

- Colors: the roles in `tokens.css`: `--color-surface`, `--color-surface-raised`, `--color-content`,
  `--color-content-subtle`, `--color-border`, `--color-surface-primary-bold`, `--color-border-danger`, and the
  rest there.
- Type: `--font-sans` for text, `--font-control` for the words on controls, `--font-mono` for
  code, the `--font-weight-*` steps, and each role's `--text-<role>` size with its `--text-<role>--line-height`
  (or the `type-body`, ... classes on the page kit).
- Shape: `--radius-sm` to `--radius-xl`, and the `--shadow-raised` and `--shadow-overlay`
  shadows.

Pick each token by what the value means, not by matching colors: the app's main action is
`--color-surface-primary-bold`, its page background `--color-surface`. Never copy the current theme's
values into the app; the point is that the app changes when the theme does.

Never define a workspace token yourself (no `--color-*`, `--font-*`, or `--radius-*` declared
in the app's own CSS, on `:root` or anywhere else). The theme defines them, and a definition of
the app's own would stand wherever the theme's does not reach, so the app would look the same
under every theme it does not fully cover. The fallback inside `var()` is the only place today's
value belongs.

An app that defines its own variables (`--accent: #d26645;`) can keep them, defined from the
tokens: `--accent: var(--color-surface-primary-bold, #d26645);`.

An app written before the design system reads contract 1's names (`--c-bg`, `--c-accent`, ...).
The page kit's stylesheet still answers to them, and so does a theme's bundle for the tokens the theme
declares, so an app that loads only the kit's script keeps following themes. A token the theme leaves alone
keeps the app's own value. The theming lint flags the old names: rename the file once with
`uv run --no-sync workspace-themes rename-tokens <file>`.

## Keep controls plain

The theme dresses a `<button>`, a text `<input>`, a `<textarea>`, and a `<select>` that carry no
`data-part` of their own: the kit marks the page, and the theme's look for its button, field, and
select parts reaches the bare controls. Give a control that should look like the workspace's its
look from the app's layer like any other element. For emphasis, add `data-variant="primary"` (or
`secondary`, `ghost`, `destructive`); a button that is only an icon is `data-shape="icon"`, and one
that is held down or chosen carries `aria-pressed="true"` (or `data-selected`).

A control that keeps a look of its own on purpose (a big colored call-to-action, a glyph-only
delete) can say so with an inline `style` or an unlayered rule of its own; it then takes the theme
only through the tokens it uses.

## Check it

```bash
uv run --no-sync workspace-themes lint-app <package>
```

lists every literal color, font family, and shadow still in the app's sources, by file and line.
Fix each, or leave it only where the app keeps a fixed look on purpose.

Then show the user the app in its window, and tell them they can switch themes with
**Change theme...** on the desktop's right-click menu, and turn the app's theming off and on
from its window menu (Theming), while they look.

## Ask about the app's icons

The reply that shows the user the app ends with this question, next to asking whether to keep the
change; never skip it. Ask whether they also want the app's icon drawn for each theme that
has an icon style of its own (`uv run --no-sync workspace-themes icon missing` names those themes and the
apps they have no icon for). Say plainly that each icon takes time to draw and costs tokens, and
that without one the app keeps its standard icon, or one derived from it, under those themes.
Draw them only when they say yes and the change is kept, with the `make-theme-icon` skill, in the background.
