# getting-started

The Getting Started app, shown to people as "Showcase" (its `display_name`; the app's name and code keep
`getting-started`): the ways into the workspace, on one page a window of the desktop
frames at the app's own origin (`docs/system/blueprint/launcher-and-getting-started/`).
Top to bottom: a heading ("What will you make?") with its lead line; a carousel of vertical reels
(`VideoShowcase`, no heading of its own) where each reel plays by itself as its slide comes up
(muted until the person turns the sound on, which then carries to the next reel) and the carousel
moves to the next slide when it ends, each slide showing its title, category tags, text and "Add to
my workspace" for its app; then a row of category filters ("Everything (n)" then Productivity,
Fun, Organization, Wellness, Creativity, Finance, Collaboration and Work) over a grid of pale green
cards (the card's still, a serif title, its tags, and a one-line description of 80 characters at
most; no heading, and no video on the card), with a "See more" link under it to
https://imbue.com/inspirations. Any card pops the app's details over the page (`TemplatePopover`,
on the shared modal: the demo, playing by itself as it opens, then the screenshots with their
captions and a strip of thumbnails, on the left; the title, tags, the longer description, a bullet
list, "Connects to", what it needs, an inline "View the repository" link, and at the very bottom
"Add to my workspace" on the right: `/install-app <repository>` for an entry published as an app,
`/use-template <repository>` for one published as a template, as its `kind` in `showcaseApps.ts`
says). It closes by its X, Escape or the backdrop. Someone who asked for less motion gets no
autoplay. "Create a new workspace" is deliberately not offered: it costs the person one of their
two workspaces.

The apps, reels and their text come from Nick's showcase package (`showcase-assets`, its
`manifest.json`), used as approved, and live in `frontend/src/views/showcaseApps.ts`; only the tags
are this page's own. The media are not in this repository: the package folder is uploaded as-is to
the onboarding media bucket at `https://onboarding-media.imbueminds.com/showcase/` (`apps/<NN>-<slug>/`
holds `card.png`, `video.mp4`, `video-poster.png` and `images/*.png`; `reels/<NN>-<slug>/` holds
`reel.mp4` and `poster.jpg`), and a file not uploaded shows a placeholder. A staging preview can
serve the package from the app's own origin instead: put the folder in
`frontend/public/assets/showcase/` (gitignored) and build with
`VITE_SHOWCASE_MEDIA_BASE=/assets/showcase npm run build`. The page's server admits images and
video from the bucket's origin (`SHOWCASE_MEDIA_ORIGIN` in `pages.py`). The template catalog is
read only for what each app's template needs. Every action starts a chat through one contract
message, `shell:start-with-text`, which the desktop runs as its launcher's primary text action;
the page names no app, and the Getting Started window stays where it is while the chat comes up
beside it. A card's pop-over opened, "Add to my workspace" taken (in the pop-over or under a reel),
and a click on the pop-over's link to the repository are each told to the shell too
(`shell:onboarding-activity`), which keeps them in its client-activity log as
`getting_started_action` events (`template_opened`, `template_adopted`,
`template_repository_opened`; desktop contracts.md section 6) with the app's slug, never the
message the action starts or the repository's address. The page wears the workspace's theme: it
is built only from the shared components and design tokens (`[theming] mode = "tokens"` in
`app.toml`).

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

- `GET /`: the page (the frontend's build, `src/getting_started/static/index.html`; until it is
  built, every app's not-built page, `app_manifest.failure_pages`, which checks again every ten
  seconds and offers Reload and, inside a shell's window, an agent to rebuild it), with its bundle
  under `/assets/`.
- `GET /api/health`: `{"status", "is_frontend_built"}`, the app's liveness probe (the update
  apply's post-restart probes cover critical apps only, which this one is not).
- `GET /api/schema`: the OpenAPI document of these routes, built from the app's url map
  (the app SDK, `imbue.app_sdk`); the manifest's `api_schema_path`.
- `GET /api/templates-catalog`: the template catalog (`catalog/README.md` at the repo root),
  fetched from `SYSTEM_INTERFACE_TEMPLATE_CATALOG_URL` (the shell's old variable name, kept
  so nothing outside the workspace changes), reused for six hours, and kept as a last good
  copy under `data/.state/getting-started/template_catalog.json`; `{"catalog": null}` when
  no URL is configured, a 503 when nothing could ever be loaded. A failed fetch is not tried again
  for a minute, except by `?retry=1`, which the app pop-over's "Try again" sends. The catalog carries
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
