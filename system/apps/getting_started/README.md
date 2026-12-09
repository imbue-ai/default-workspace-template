# getting-started

The Getting Started app, shown to people as "Showcase" (its `display_name`; the app's name and code keep
`getting-started`): the ways into the workspace, on one page a window of the desktop
frames at the app's own origin (`docs/system/blueprint/launcher-and-getting-started/`).
Top to bottom: a heading ("What will you make?") with its lead line; "See it in use", a carousel
of short videos of people using what they built (`VideoShowcase`; the three slides are placeholders
until the videos are hosted, and a slide's button opens its listing when the catalog carries it);
and "Featured", one grid of every template and published app the catalog carries, drawn as the
brand's Inspirations page draws them (the picture alone, a serif title, a category tag naming the
first shelf that lists it other than the one that orders the grid, and the description), with the
catalog's first shelf leading and a "See more" link under it to https://imbue.com/inspirations.
Any card pops its details over the page (`TemplatePopover`, on the shared modal: the picture on
the left; the title, write-up, needs, a link to its repository and two actions on the right;
closed by its X, Escape or the backdrop). A template is adopted into this workspace ("Make it
mine") or a new workspace is made from it; a published app's are "Add to this workspace", which
starts a chat on `/install-app <repository_url>`, and "Create a new workspace with this", which
asks the agent to create a workspace with the app installed (through the `imbue-studio` skill).
A shelf entry that names no template and no app the catalog carries is dropped, so the page never
shows a card it cannot act on. Every action starts a chat through one contract
message, `shell:start-with-text`, which the desktop runs as its launcher's primary text action;
the page names no app, and the Getting Started window stays where it is while the chat comes up
beside it. The page wears the workspace's theme: it is built only from the shared components and
design tokens (`[theming] mode = "tokens"` in `app.toml`).

The page is set in the brand typefaces: Caslon Ionic for the heading and featured titles, ABC
Diatype Semi-Mono for the overlines and tags, and ABC Diatype for the body (the lead line
included). Diatype and Semi-Mono are the workspace's own type, which the shell fetches from
imbue.com and every app serves. Caslon Ionic is licensed and this repository is public, so its file
is never committed: put `CaslonIonic-Regular-Web.woff2` in `frontend/public/assets/fonts/`
(gitignored) before `npm run build`, and the bundle serves it under `/assets/fonts/`. Without it
the headings fall back to a system serif (`style.css` names the stack). The brand's own colours and
the Caslon face are listed in `system/libs/workspace_ui/design-allowlist.json`.

It runs as the `getting-started` supervisord program (`system/supervisord.conf.d/getting-started.conf`)
from the workspace venv (`.venv/bin/getting-started`), serving on
`http://127.0.0.1:8030`:

- `GET /`: the page (the frontend's build, `src/getting_started/static/index.html`; a
  placeholder until it is built), with its bundle under `/assets/`.
- `GET /api/health`: `{"status", "is_frontend_built"}`, the app's liveness probe (the update
  apply's post-restart probes cover critical apps only, which this one is not).
- `GET /api/schema`: the OpenAPI document of these routes, built from the app's url map
  (the app SDK, `imbue.app_sdk`); the manifest's `api_schema_path`.
- `GET /api/templates-catalog`: the template catalog (`catalog/README.md` at the repo root),
  fetched from `SYSTEM_INTERFACE_TEMPLATE_CATALOG_URL` (the shell's old variable name, kept
  so nothing outside the workspace changes), reused for six hours, and kept as a last good
  copy under `data/.state/getting-started/template_catalog.json`; `{"catalog": null}` when
  no URL is configured, a 503 when nothing could ever be loaded. The catalog carries
  `templates`, `apps` (empty for a catalog that lists none), and `shelves`; each template's
  drawing and each app's icon is resolved to a URL (`thumbnail_url`, `icon_url`).
- `GET /_static/app_contract.js`: the shell's browser-side contract module, served from this
  origin as every app serves it.
- `GET /_static/themes/<path>`: the workspace's theme bundles and the files they load, served
  from this origin as every themed app serves them (`workspace_themes.flask_routes`).

On startup it registers `app.toml` and its port through `forward_port.py`. It opens no
window of its own: a new workspace opens on the welcome chat, and the desktop's tour
introduces the apps (a workspace made before this kept the window it was given; the ledger
that recorded it, `data/.state/getting-started/first_window.json`, is left alone).
A boot with `--no-register` skips the registration, which would reach
the live workspace: that is how its `[preview]` table boots it (`getting-started --no-register
--state-dir {scratch}/state` on a free port, what `update-app`'s `preview_app.py` runs), with
the catalog cache in the scratch state directory.

The frontend (`frontend/`) is a member of the npm workspace at `system/package.json`, built
into `src/getting_started/static/` by `npm run build`; its tests run with `vitest run`.

```bash
# Backend, from the repo root
.venv/bin/getting-started

# Frontend
cd system/apps/getting_started/frontend && npm run dev

# Tests
cd system/apps/getting_started && uv run --no-sync pytest
```
