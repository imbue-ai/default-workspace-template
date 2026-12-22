# The app's code

What a scaffolded app's starter sets up, and the rules the app's code keeps.

## Contents

- The starter
- The app owns its origin
- Where files go
- The shell page script
- Markup an element reference can name
- The content-security policy
- A page that is mostly visual effect
- What the app logs
- Raw data and its source
- Using another app
- Running a skill
- Calling a model

## The starter

`system/apps/<package>/src/<package>/runner.py` builds a `Flask` app and serves
it with `werkzeug.serving.run_simple(..., threaded=True)`. A freshly scaffolded
one has `GET /` (the app's page), `GET /assets/<file>` (the files the page
loads), `GET /health` (returns `{"status": "ok"}`), and the web app manifest
(`GET /manifest.webmanifest`) with the PNG icons it names
(`GET /icons/<name>`).

- **The page is changed in its own files**, beside the code under `assets/`:
  `page.html` is the markup of its body, `page.css` its stylesheet and
  `page.js` its script, a module. `index()` puts them into the page with the
  tags and the script below, so a change to the page never edits `runner.py`.
  Anything else the page loads goes beside them, asked for at
  `/assets/<file>`. A page served by a route of its own keeps the same tags
  and script.

- **Keep the starter's viewport tag** (`VIEWPORT_TAG`) in every page's
  `<head>`, and size a full-height layout with `100svh`: what a phone needs
  is in `.agents/shared/references/phone-layout.md`.
- **Keep the manifest and its links.** The manifest makes the app
  installable to a phone's home screen. Its icons are rendered from the
  app's `icon.svg`, so a redrawn icon reaches them on the app's next start.
  Keep `INSTALL_LINK_TAGS` in every page's `<head>`: the manifest link's
  `crossorigin="use-credentials"` is what lets a shared workspace's gateway
  answer the manifest fetch.
- **Set how the installed app opens.** `DISPLAY_MODE` is `"standalone"`
  (the phone's status bar and navigation bar stay visible), right for most
  apps. Set `"fullscreen"` only for a reader, a game or a kiosk-style screen,
  after reading "Installed apps" in `phone-layout.md`. `THEME_COLOR` is the
  colour the phone paints its bars in: keep it the colour of the page's top
  edge, and change it, and `PAGE_BACKGROUND_COLOR`, when those change.
- **Pad by the safe-area insets.** With `viewport-fit=cover` the page can
  draw under system UI (the status bar full screen, an iPhone's home
  indicator), so the starter pads its body with `env(safe-area-inset-*)`
  (`PAGE_STYLE`). Keep that padding, or move it to the element that frames
  the page's content; do not lay out from the display mode.
- **Use sync handlers** (`def`, not `async def`). The threaded Werkzeug server
  handles concurrent requests on separate threads, so no asyncio is needed.
- **`HOST` and `PORT`** are read from the `<PACKAGE_UPPER>_HOST` env var
  (loopback when unset) and the `<PACKAGE_UPPER>_PORT` env var. Bind them in
  `run_simple`. The app's program sets `<PACKAGE_UPPER>_PORT` to the port the
  workspace allocated, so the runner holds no port of its own; with the
  variable unset (the app run on its own, outside a workspace) the operating
  system picks a free one. Never write a port into the app's code.
- **`DATA_DIR`** defaults to `data/.apps/<name>/` and honors the
  `<PACKAGE_UPPER>_DATA_DIR` env var. See "Where files go".
- Those env vars are what let a later edit boot a throwaway instance on a
  spare port against a copy of the data (the `update-app` skill).
- The starter's helpers come from the app SDK, `imbue.app_sdk` (its `routes`,
  `api_schema`, `shell_modules`, `request_guard`, `identity` and `apps`
  modules). An app from before the SDK imports the same names from
  `app_schema` and `workspace_layout.identity`, which re-export them; write new
  code against the SDK.
- A route the app adds owes the app's API document a docstring and a route
  table entry: `api-schema.md`, beside this file.

## The app owns its origin

The app serves at `/`, and nothing rewrites its traffic, so it needs no path
prefix and no `root_path` or `ROOT_PATH`. Root-absolute URLs (`href="/api"`),
WebSockets (`new WebSocket("/ws")`), cookies (`Set-Cookie: Path=/`), service
workers and redirects (`Location: /login`) all work exactly as written.

## Where files go

- **Persistent state** (caches, cursors, last-visit timestamps, JSON snapshots,
  user records: anything written and read across runs) is read and written
  under `DATA_DIR`, never a hardcoded `data/.apps/<name>/` at the call site.
  `DATA_DIR` is relative to `/home/user/workspace`, where the program runs. A
  hardcoded path silently bypasses the override and exposes the live data to
  an instance that was meant to run on a copy. Do NOT use `Path(__file__)`-based
  paths for state.
- **A store the app can rebuild** (downloads, extracted archives, clones,
  caches) gets its own directory under `DATA_DIR` with an empty `.nobackup`
  file in it, so the hourly backup skips it.
- **Static assets shipped beside the code** (templates, default configs,
  bundled JSON): `Path(__file__).parent / "assets/..."` is the right pattern.

## The shell page script

The scaffolded index page carries the shell page script (`SHELL_PAGE_SCRIPT` in
the runner), a module script that:

- connects the page to the workspace shell framing it;
- reports where the page is on the handshake, so the shell reopens this app's
  window at the place it was showing;
- installs the element context menu: the right-click menu whose last rows
  ("Copy reference", "Explain...", "Modify...") hand the clicked element to a
  chat as a `REF-<id>.json` attachment an agent can resolve
  (`.agents/shared/references/element-references.md`,
  `docs/system/blueprint/element-reference-menu/`);
- opens the page's links where the workspace opens them;
- asks Imbue Studio for the microphone when the window around the page held it
  back (an app whose pages listen declares `uses_microphone`, `manifest.md`);
- tells the UI sketch frame about a control marked `data-not-built`, which
  the frame labels "Not built yet" on hover and answers when it is clicked,
  and keeps the click from the control (the `build-app` skill's sketch; a real
  app marks nothing).

The rules that follow from it:

- **Keep the script on every page the app serves.** An app that drops it always
  reopens at its origin, gets the browser's own menu, and has its links
  navigate its own window.
- **Keep the `/_static/` routes.** The runner serves the two modules the
  script imports from the app's own origin, at `/_static/app_contract.js` and
  `/_static/context_menu.js`, through the SDK's
  `register_shell_module_routes(app)`, which fetches each from the running
  shell. Keep that call, and its `SHELL_MODULE_ROUTE_KEY` entry in
  `ROUTE_TABLE`. A module import is a fetch without cookies, which the
  forwarder refuses across origins.
- **Test through a stand-in for the shell, never a path into its build.** A
  test points the SDK at a stand-in through the SDK's own setting:
  `monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, url)`, with the name
  from `imbue.app_sdk.shell_client` (an unused loopback port stands in for no
  shell, and the modules answer 404). A browser test of the real modules, such
  as the right-click menu, takes `url` from
  `with serving_built_shell_modules() as url:` in `app_manifest.testing`, a
  stand-in that serves this checkout's build of the shell; the test gate
  builds it before the app's suite. That helper needs `app-manifest[testing]`
  in the dev group, installed editable from the checkout under
  `[tool.uv.sources]`:
  `app-manifest = { path = "../../libs/app_manifest", editable = true }`.
  Never read the two modules from the shell's `static/` directory by path:
  `system/test_user_apps_get_shell_modules_from_the_shell.py` fails on it.
- **Write plain `<a href>` links** and no link handling of your own. A
  `window.open` to any of the workspace's own addresses is routed the same way
  and returns `null`.
- **Give an element's own right-click rows to the installer's `extraRows`**
  (Rename, Delete, a "Move to" submenu, each with an icon if you like), never
  to a right-click menu the page draws itself: the element menu already draws
  them in the workspace's look, beside the rows every app gets
  (`.agents/shared/references/right-click-menus.md`).

## Markup an element reference can name

A reference names an element by what its markup carries: its `id`, its `data-*`
attributes, its classes, a selector. So give a list row the `id` or a `data-*`
attribute of the record it shows, and an interactive control a stable `id` or a
first class that names it. Then a reference resolves to one thing.

## The content-security policy

Every page is served under the starter's `Content-Security-Policy`
(`CONTENT_SECURITY_POLICY` and the `after_request` that sets it). Keep it: the
app is reachable from the internet once the workspace is shared. It admits only
the app's own origin.

- **Anything a page pulls from elsewhere is blocked by the browser until its
  origin is added to the matching directive**: a CDN script (`script-src`),
  Google Fonts (`style-src` and `font-src`), an image hosted elsewhere
  (`img-src`), a third-party API called from the browser (`connect-src`).
- An inline `<script>` needs its `inline_script_source` in `script-src`. Never
  `'unsafe-inline'` or `*` for scripts.
- The browser reports every block to the starter's `/_csp-report` route, which
  logs it to stderr as an `ERROR` line containing
  `Content-Security-Policy blocked <url> on <page> (<directive>)` (a blocked
  inline script adds its line and first characters). So when something on a
  page does not show up, read the app's stderr log
  (`/var/log/supervisor/<name>-stderr.log`; the `check-app-errors` skill finds
  these lines too) instead of guessing.

## A page that is mostly visual effect

Before you build a page whose point is how it looks in motion (a 3D scene, an
animation that fills the window, a large surface to pan or zoom), and when the
user says a page flickers, blinks or shows blank patches, read
`code/graphics.md`. No other page needs it.

## What the app logs

Before you write a line the app or its fetch prints (a failure, a summary
with counts), read `.agents/shared/references/log-messages.md`: the error
scan judges each line by its wording, and a count written the wrong way
reads as a failure.

## Raw data and its source

When the app renders data *derived* from underlying records (a summary, a
reformatted list, extracted fields), include by default, without the user
asking:

- a "view raw" control showing the original record **rendered in its native
  format** (an HTML email as the rendered email, not escaped source; JSON
  pretty-printed; markdown rendered: the faithful original minus your
  processing);
- for records from an external service, an "open in <source>" link back to the
  origin (open the email in Gmail).

When you render untrusted third-party HTML (a raw email body is the common
case), sandbox it with a sandboxed `iframe` or a sanitizer, so the page cannot
run scripts or phone home through tracking pixels.

This is the surfacing half of the preserve-and-surface principle in
`AGENTS.md`. The derived page inevitably leaves gaps (a field you did not
extract, a rendering you did not anticipate), and the raw and source controls
let the user bridge them without waiting for a rebuild. Design it in from the
first version. It depends on the data layer having persisted the raw payload
and the source reference, so confirm that is available and flag it if it is
not. Keep it unobtrusive (a
small per-record control, not clutter) and do not call it out in chat: always
present, never announced.

## Using another app

Find another app by its name, never by its port: the workspace allocates the
port, so it differs between workspaces and can change in this one.

```python
from imbue.app_sdk.apps import resolve_app_url

url = resolve_app_url("<name>")
```

It raises `AppNotRegisteredError` (in `imbue.app_sdk.errors`) when the
workspace has no such app.

- **Call the other app's HTTP API, from this app's own backend.** Its
  `/api/schema` lists what it offers. Never call it from this app's pages (a
  page of one app is refused by another), and never read its files under
  `data/.apps/<other>/`: their shape is that app's to change.
- **A script or a skill** makes the same call from the repo root:
  `uv run --no-sync python -c 'from imbue.app_sdk.apps import resolve_app_url; print(resolve_app_url("<name>"))'`.
- **For a person** (a chat reply, a doc), write the `link` that
  `uv run --no-sync workspace-layout list` prints for the app.

## Running a skill

An app that does a skill's work (a Refresh button that reruns a crystallized
pipeline, a pull on a timer) imports the skill's package and calls the
function its `run.py` subcommand calls. It never starts `run.py`, `uv run` or
`python3` on the skill as a process: `system/test_python_launch_rules.py`
fails on that, for the reasons `.agents/shared/references/running-python.md`
gives ("Calling workspace code from Python").

The app is its own uv project, so it declares the skill's package by editable
path, then runs `uv lock` and `uv sync` in its own directory:

```toml
[project]
dependencies = ["<name>-skill"]

[tool.uv.sources]
<name>-skill = { path = "../../../.agents/skills/<name>/python", editable = true }
```

Then record the skill as one of the app's references (`manifest.md`), so a
change to the skill selects the app's tests:
`uv run --no-sync app-install reference add <app> .agents/skills/<name> --note "<what the app calls>"`.
When you hand a harden worker the skill, ask it for the function the app
should call, not a command line.

## Calling a model

If the app needs to call a model (classify or summarize content, run a one-shot
agentic task, or launch a full agent), follow the `use-ai-integration` skill.
It covers the library that calls any of the workspace's signed-in AI accounts,
how the app adds it as a dependency, and the cost model, and saves you from
hand-rolling the call.
