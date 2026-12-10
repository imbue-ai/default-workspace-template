# style_guide (the app)

The Style Guide: one page cataloguing the workspace's design system, the shared
library every frontend draws with (`system/libs/workspace_ui`). It is the
workspace's counterpart of Imbue Studio's own styleguide page: a sticky
contents list beside the catalog, in three groups.

- **Foundations**: a colour picker that tries any workspace colour on the
  whole page (through the shared recipe, `themes/workspaceColor.ts`); every
  colour role, in one table of swatch, utility, value as written and the
  colour it resolves to now; the twelve-step families; the computed hover and
  pressed states; the eight type roles and literal; spacing, sizes, radii,
  elevation, focus placements, the disabled and dimmed opacities, motion,
  layers, and the whole icon set.
- **Components**: the Button in every variant, size and state, text fields,
  Checkbox and Switch, the Dropdown and the SegmentedControl, the Menu (with
  a header, a section label, a submenu, check rows, a disabled and a danger
  row), hover tooltips, coach marks, badges, banners in every tone, toasts
  (plain, and lasting with their details and buttons), cards, the Modal and
  the notice (with its details) and delete-confirmation dialogs, the page
  patterns of `page.ts`, and the surfaces stacked as the apps stack them.
- **Theming**: what a theme of contract 2 sets, every part a theme can style
  with the section that shows it, and a framed plain-HTML page
  (`/page-kit-sample`) wearing the page kit.

Nothing here is a copy. Every token is read out of the library's
`tokens.css` at build time (`frontend/src/models/tokens.ts`), so a new token
appears with no edit to this app; the components are the library's own, so a
change to one shows here on the next build. The type roles are the one
hand-kept list, because each is a utility and the Tailwind scanner only emits
a utility it reads as a literal.

The app is themeable in `tokens` mode: it wears the theme the shell names, from
its own origin (`/_static/themes/`), so under a theme every swatch and control
is that theme's, and each value caption shows what the page wears now, with
the standard value struck through beside any value the theme changed. Its
icon under Classic Mac and Windows 2000 is in each theme's `icons/style-guide.png`.

The page is a build of `frontend/`, one of the npm workspace's frontends
(`system/package.json`), into `src/style_guide_app/static/`; the Flask server
in `src/style_guide_app/server.py` serves it at `/`, its bundle under
`/assets/`, and `/api/health`, on port 8060. It stores nothing. Until the page
is built, `/` is every app's not-built page (`app_manifest.failure_pages`),
which asks an agent to rebuild it through the shell's app contract module, so
the app serves that module too (`/_static/app_contract.js`), and the page kit's
stylesheet it wears (`/_static/workspace_theme.css`).

It does not start at boot, and is not listed until it has been started once
by hand: `supervisorctl start style-guide` registers it and starts it. From
then on it is in the launcher, the shell holds its port and starts it on the
next request for its page, and stops it a minute after its last window closes
(`stop_when_no_windows`).
