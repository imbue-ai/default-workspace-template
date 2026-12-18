# Frontend choices

The page is built on the workspace's design system (`docs/system/design-system.md`), so it looks like the
workspace's own apps and follows the user's theme and workspace colour. The scaffolded page already loads the page
kit (`/_static/workspace_theme.css` and `/_static/workspace_theme.js`, before `page.css`): it sets the fonts, the
page's background and text, and draws plain controls as the system's components. Use these defaults unless the user
asks for a look of their own, or the task clearly needs one; then do what they ask, and follow
`docs/system/themeable-apps.md` so the app still follows the theme where it can.

## Overall design
Clean, modern, functional design. No unnecessary gimmicks. Don't over-use visible cards.

## Controls: plain HTML, marked by what they are
- `<button>` is a secondary button. Add `data-variant="primary"` (the page's main action, one per view),
  `"ghost"` (quiet, no box), or `"destructive"`. `data-size="sm"` for a small one, `data-shape="icon"` for an
  icon-only one, `aria-pressed="true"` for a toggle that is on.
- Text `<input>`, `<textarea>`, `<select>` and `<input type="checkbox">` are already styled. `aria-invalid="true"`
  marks an invalid field. `<label>` is already the label style.
- Mark the rest with `data-part`: `"tile"` (a card or a choosable tile), `"list-row"` (a row in a list;
  `aria-current="true"` for the current one), `"badge"` with `data-tone="neutral|success|warning|danger"`,
  `"dialog"` (or a plain `<dialog>`), `"menu"` and `"menu-item"`, `"tooltip"`.
- A notice in the page is `<div class="banner" data-tone="...">`; a floating one is `class="toast"`.
- Text roles: `h1` is the page title, `h2` a section, `h3` a card or row title, `small` a caption; or the classes
  `type-display`, `type-heading`, `type-title`, `type-label`, `type-body`, `type-caption`, `type-micro`, and
  `type-literal` for keys, paths, IDs and code.

## Your own CSS: tokens only
`page.css` lays the page out (grid, flex, gaps, widths) and styles your own elements with the tokens, never a
literal colour, font, radius or shadow. Keep its rules inside its `@layer app { }`, so a theme's rules win where
they set something:

- Surfaces: `--color-surface` (the page), `--color-surface-raised` (cards, fields), `--color-surface-sunken`
  (wells, code), `--color-surface-selected`, `--color-surface-primary-bold` (main action), and per tone
  `--color-surface-{success,warning,danger,accent}` (pale) and `-bold` (solid), `--color-surface-neutral`.
- Text: `--color-content`, `--color-content-subtle`, `--color-content-subtlest`; on a pale tone surface
  `--color-content-on-{success,warning,danger,neutral}`; on a bold surface `--color-content-inverse`; on the primary
  `--color-content-on-primary`; a tone as text on the page `--color-content-{success,warning,danger,accent}`.
- Borders: `--color-border`, `--color-border-subtle`, `--color-border-strong`, `--color-border-selected`.
- Type: `--font-sans`, `--font-mono`; sizes `--text-{display,heading,title,body,caption,micro}` with their
  `--text-<role>--line-height`; weights `--font-weight-{regular,medium,bold}`.
- Shape and depth: `--radius-{sm,md,lg,xl,full}` (6, 8, 12, 16); `--shadow-raised`, `--shadow-overlay` only for
  things on a layer of their own (menus, dialogs, popovers), never a card.
- Sizes: `--control-md` (36), `--control-sm` (28), `--control-row` (32), `--icon` (16). Spacing is any multiple of
  4px.
- Motion: `--duration-{fast,base,slow}`, `--ease-out`. Disabled: `opacity: var(--opacity-disabled)`.

Never declare a `--color-*`, `--font-*`, `--text-*` or `--radius-*` token yourself: the theme sets them. Your own
variables are fine when defined from a token (`--bar: var(--color-surface-accent-bold);`). Colours that encode data
(a chart's series) may be literals.

## Dark mode
There is no dark mode; the theme decides the colours.

## On writing
Words appear in a design for one reason: to make it easier to understand and use. They are design content, not decoration. Bring the same intentionality and minimalism to copywriting that you would bring to spacing and color. Before writing anything, ask what the design needs to say, and how it can best be said to help the person navigate the experience.

Write from the end user's perspective. Name things by what users will understand in simple language, not by how the system is built. A user manages notifications, not webhook config. Describe what something is or does in plain terms rather than selling it. Being specific and legible to new users is always better than being clever.

Use active voice as default. A CTA says exactly what happens when it is used: "Save changes," not "Submit." An action keeps the same name through the whole flow, so the button that says "Publish" produces a toast that says "Published." The vocabulary of an interface is the signposting for someone navigating the product. Cohesion and consistency are how people learn their way around.

Treat failure and emptiness as moments for direction, not mood. Explain what went wrong and how to fix it, in the interface's voice rather than a person's. Errors don't apologize, and they are never vague about what happened. An empty screen is an invitation to act.

Keep the tone conversational: plain verbs, sentence case, no filler, with tone matched to the brand and the audience. Let each written element do exactly one job.
