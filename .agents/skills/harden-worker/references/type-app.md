# Type: app

An app -- a scaffolded Flask lib under `system/apps/<package>/`, registered by
its own `system/supervisord.conf.d/<name>.conf`, served at its own browser origin
(`http://<name>.<workspace-host>/`, routed straight to the app's registered
port). This reference describes what an app *is*; for how to
run and test a web frontend in isolation, see
`.agents/shared/references/web-frontend-testing.md`.

## Contents

- Where the source lives
- Running and testing
- Working in isolation
- Stored data that changes shape
- Phone and sharing checks
- Critical apps

## Where the source lives

An app's footprint is its own directory, the supervisord program blocks that
run it (each in its own `system/supervisord.conf.d/` drop-in), and its
references: the skills, scripts, and docs elsewhere in the workspace that use
it. It may be the only consumer of its references, or they may be shared.
The scope file (`harden-creation.md`) is that footprint resolved to literal
paths.

An app the workspace built or installed has a record,
`system/config/apps/<name>.toml`, which `app-install` keeps. Everything such an
app owns lives in its own directory, and what the workspace holds for it
outside that directory is the record and the files `app-install` generates.
Never edit the record or a generated file by hand. A built-in app has no
record.

- The scaffolded lib: `system/apps/<package>/src/<package>/runner.py` (the Flask app
  and routes), plus its `pyproject.toml`, `README.md`, and
  `test_<package>_ratchets.py`. This is the first entry of the scope file's
  `primary`; an app with a record also lists its record and its skill links
  there.
- A skill the app carries (one it took in when it was published, or was
  installed with) lives at `system/apps/<package>/skills/<skill>/` and is
  part of the app by where it is: it is in the app's footprint because it is
  in the app's directory, with nothing to declare. Harden it in the app's
  pass, never as a creation of its own. `.agents/skills/<skill>` is a link to
  it that `app-install` generates, and the scope file lists that link under
  the app's `primary` beside the app's directory.
  Edit the files under the app's directory: git reports a change there, and
  reports the link as one path, never a change through it. `skill:<skill>`
  resolves through the link to the app, so a pass names the app once, as
  `app:<name>`, and one that names both is refused as one creation named
  twice. Never add a skill there yourself: a skill you build for the app is
  made under `.agents/skills/` and registered as a reference (below), and
  publishing the app is what moves it in. The app's
  routines (`routines/`) and environment units (`env.d/`) live in its
  directory.
- The app's program entry at `system/supervisord.conf.d/<name>.conf` -- you
  do not touch it. For an app with a record it is generated from `app.toml`
  and the record: change the manifest and run `uv run --no-sync app-install
  regenerate <name>`. The app is a standalone uv
  project with its own `uv.lock` and `.venv` (`uv add` in its directory changes
  its dependencies), so the root `pyproject.toml` and `uv.lock` need no entry.
- A background service the app owns (a `<app>-<role>` program) also
  lives in the app's folder; treat it as part of the app, and its
  `[program:<app>-<role>]` block as one more `wiring` section beside the app's
  own. An app with a record declares it as a `[[services]]` entry in its
  `app.toml`, and its program file is generated like the app's own. A
  `[wiring]` table is read only in a built-in app's manifest.
- The references: the skills, scripts, and docs built for this
  app that sit outside its directory, each with a `note` naming the surface it
  uses. For an app with a record they are the `[[references]]` entries of the
  record; `[[references]]` in its `app.toml` is not read, so add none there.
  For a built-in app they are the `[[references]]` entries of its `app.toml`.
  A change that lands outside the footprint -- `diff.outside_footprint` in
  the scope file names it -- is registered there when the file belongs to the
  app, rather than left unclaimed. When the app has a record, register it
  with the installer, never by editing the record:

  ```bash
  uv run --no-sync app-install reference add <name> <path> --note "<the surface it uses>"
  uv run --no-sync app-install reference remove <name> <path>   # an entry whose path no longer uses the app
  ```

  `add` writes the entry into the app's record and commits that one file on
  your branch (`reference_added`); it works in your worktree. It is `refused`,
  with the reason in `detail`, for a path the record already lists and for
  one a reference may not name: a reference is a literal path that exists,
  outside every app's directory, reached through no symlink, and not under
  `system/vendor/` or `data/`. A skill the app carries is therefore never a
  reference: it is inside the app. Regenerate the scope file afterwards, and
  list the path in your report under `References registered:`.
- `[scope] exclude` in the `app.toml` of an app with a record is relative to
  the app's directory (`seed/**`, not `system/apps/<package>/seed/**`), so the
  manifest means the same in every workspace the app is installed into. A
  built-in app's globs are relative to the repo root.

## Running and testing

Before you run or test the app, read
`.agents/shared/references/web-frontend-testing.md` for the isolated-instance
and rendered-page rules. App specifics:

- A user-built app is a standalone uv project
  (`.agents/shared/references/running-python.md`, "User packages are standalone
  projects"): your worktree links its venv and leaves it empty, so fill it
  from the app's own lock once, with `uv sync --locked` in its directory,
  before anything runs from it; a new dependency is `uv add
  ...` **in its directory**, committing its own `pyproject.toml` and `uv.lock`,
  never the root's. A built-in app is a root workspace member: a fresh worktree
  has no root `.venv`, so run `uv sync --all-packages` once before any `uv run`,
  and `uv add` at the root.
- Add a `test_<package>.py` for the routes. While you iterate, run a user-built
  app's suite from its own directory, against its own venv; the root pytest
  configuration skips user packages, so a run by path from the repo root
  collects nothing. The gate runs it from there too, so a test resolves repo
  paths from its own file (as the scaffolded `runner_test.py` does), not from
  the working directory. A built-in app's suite runs by path from the repo
  root, where the root pytest configuration applies and the app's repo-relative
  paths resolve (the shell's and the chat's suites are their own pytest roots,
  run from their own directories):

  ```bash
  (cd system/apps/<package> && uv sync --locked && uv run --no-sync pytest)   # a user-built app, plus test_<package>_ratchets.py
  uv run --no-sync pytest system/apps/<package>           # a built-in app
  ```

  Its pages import the shell's two browser modules. An app built on the app
  SDK serves them by fetching them from the running shell
  (`register_shell_module_routes`) and answers 404 for both when no shell
  runs, so its pages load without the shell's features. Its tests stand in for
  the shell, and a browser test of the real modules, such as the right-click
  menu, gets this checkout's build of them from the stand-in
  `app_manifest.testing.serving_built_shell_modules`. A built-in app may
  instead read them from the shell's `static/` directory by a path relative to
  the repo root, where its suite runs; a user-built app may not. That build is
  gitignored and a fresh worktree lacks it: build it once before you run
  those tests yourself (`uv run --no-sync app-manifest ensure-frontends`), as
  the gate does before a built-in app's browser tests and before any run of a
  user-built app's suite.

  The gate is `harden-creation.md`'s "The test gate": `select-tests` turns the
  app's references into the suites that exercise them (a referenced
  skill's tests run when the app's surface moves), along with everything else
  the change reaches.
- An app that fetches its own data has a fetch entry point inside its
  package. It is part of the app and of this pass: give it tests, with
  fixtures for what the source answers. Move it into a skill of its own only
  when something other than the app needs to run it. It captures all
  reasonable fields of each record in the calls it already makes, and
  paginates when the ask needs it, with no extra call just to gather more.
  When it turns batches of raw records that keep arriving and overlap into a
  store, build that by following the `data-pipeline-builder` skill, with its
  modules and their tests in the app's package.

## Working in isolation

Beyond the live-instance rules in `web-frontend-testing.md`: do not run `workspace-layout
open` / `refresh` / `list` against the served tree.

To run the app from your own checkout, whatever the app, boot a private
instance of it from the root of that checkout:

```bash
PREVIEW=.agents/skills/update-app/python/update_app_skill/preview_app.py
URL=$(uv run --no-sync $PREVIEW up --app <name> --worktree . --private)
uv run --no-sync $PREVIEW refresh --app <name>      # after a further edit
uv run --no-sync $PREVIEW down --app <name>         # when you are finished
```

It runs over a scratch copy of the app's data, with no window and nothing
registered, and `up` and `refresh` return once it answers. Never start the
app's module on a spare port by hand.

## Stored data that changes shape

When the pass changes the shape of what the app stores under
`data/.apps/<name>/` (a renamed field, a file split in two, a new required
key), the app brings older data forward itself when it starts, before it
serves a request, and a test covers the conversion. Never convert the data by
hand and leave the app unable to read the old shape: a published app is
updated in workspaces where its data outlives its code, and nobody there
knows what the old shape was.

## Phone and sharing checks

The user built and confirmed the app on a desktop, as its owner, so two ways
of reaching it went untried: from a phone, and by someone else. Once sharing
is on, the app has its own public address (`build-app`'s "The shared (public)
URL"), and the user can open it from their phone's browser (the
`use-from-phone` skill) or grant it to other people and to visiting agents. The crystallize pass runs these checks after its first
milestone (`op-crystallize.md`, Stage 3). Each finding is either fixed and
covered by a test, or named in your report; none is a reason to stop the pass.

### On a phone

A phone shows one window at a time, filling the screen, or the app's own
link opened directly in its browser; either way the app's page gets a
phone-sized viewport and a finger instead of a mouse. Drive the isolated
instance (`web-frontend-testing.md`) in a browser context at 393x852 and at
852x393 with `has_touch=True` and `is_mobile=True` (without `is_mobile`,
Chromium ignores the page's viewport tag and does not draw what a phone
does), and check:

- The page carries `<meta name="viewport" content="width=device-width,
  initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">`.
  Without the first two a phone draws the desktop layout shrunk to fit; the
  last two decide the safe-area insets and what the keyboard does
  (`.agents/shared/references/phone-layout.md`).
- A root that fills the screen is `100svh` (`h-svh`), never `100vh`,
  `100dvh`, `100lvh`, `h-screen` or `h-dvh`, which leave the bottom of the
  page off screen on Android. Grep for them: the browser here shows every
  unit at the same height, so a screenshot cannot catch it
  (`phone-layout.md`).
- An element with a long-press action of its own carries `user-select: none`,
  and text people read or copy does not. Its menu opens from a hold timer
  started on `pointerdown`, not from `contextmenu`, which iOS Safari never
  fires on a long press (`phone-layout.md`, "Long press").
- Nothing scrolls sideways at 393 wide
  (`document.documentElement.scrollWidth <= 393`; not `window.innerWidth`,
  which an emulated phone widens to fit a page that overflows): a wide table
  or code block scrolls inside its own container, and fixed widths give way
  to the screen's.
- Every action the desktop offers can be done by tapping. Nothing is reachable
  only on hover (a row's buttons that appear on hover, a tooltip that holds
  the only copy of a value), controls are big enough to tap (about 44px), and
  a menu or dialog fits on screen and closes.
- A text field's font is at least 16px, or iOS zooms the page when it gains
  focus.

The user confirmed the desktop layout, so a fix for a phone applies only on a
phone, never as a new desktop look: under the media queries the workspace's
own apps switch on (`system/libs/workspace_ui/src/device_queries.ts`), a
phone-sized viewport either way round, which covers 852x393 where a
`max-width` breakpoint does not, or `(pointer: coarse)` for what a finger
needs (hover-only controls, tap targets). Look at the screenshots at both
phone sizes and at the desktop size the user confirmed, as
`web-frontend-testing.md` requires for any page you change. Commit one
`browser` test in that phone context (393x852, `has_touch=True`,
`is_mobile=True`; `page.tap` fails without touch) that asserts no sideways
scroll and runs the app's main action by tapping it. The repo-root
`conftest.py` does not reach a user-built app's suite, so the scaffold gives the
app's own dev group `playwright` and `pytest-timeout` and registers the `browser`
and `frontend` marks in its `[tool.pytest.ini_options]`; launch Fortress by its
path inside the test, as `AGENTS.md` says. An app scaffolded before that lacks
them: check its `pyproject.toml`, and add what is missing in its directory
(`uv add --dev playwright pytest-timeout`, which also syncs its venv) and the
marks to its `[tool.pytest.ini_options]` before writing the test.

### When it is shared

Over a share, every route answers whoever holds a grant on the whole
workspace or on this app (`system/services/share_gateway/README.md`,
"Grants"), and a visiting agent scoped to it ("Visiting agents" there), not
just the pages the user clicks. Each request carries `X-Imbue-Identity`
("Request identity" there): `owner` is always present; a person over a share
adds `user_id` and `email`; a visiting agent adds `agent_id`, `agent_name` and
`granter`, with no `user_id` ("Visiting agents", "Admission"); and a request
with no header is the owner's, which is safe only from loopback under a
loopback `Host`. Every built-in app installs a guard for that and the scaffold
does not, so add `install_request_guard(app, exempt_rules=frozenset())` from
`imbue.app_sdk.request_guard` right after the app is created, ahead of every
other request hook (`exempt_rules` names a
route meant for pages of other origins). It answers 403 to a page of another
origin and to a header-less request from anywhere else. A header that does
not parse is never read as the owner's: `parse_identity_header` raises on it
and the guard answers that with a 400, so a route that reads the identity
answers 400, and a route that never reads it does not see the difference.
Read the identity with `imbue.app_sdk.identity`, as the shell and the chat
app do; it is part of the app SDK the app already depends on. Use `parse_identity_header`,
`is_owner_participant`, and `participant_key_of`, which names the requester
`user:<id>`, `agent:<id>`, or `owner`. Locally the header looks the same, so
the test client exercises all of this without turning sharing on.

What an app can enforce is narrow, so neither the app nor your report claims
more:

- Sharing grants decide who gets in; there are no read or edit roles. By
  default anyone admitted can do whatever the app's API allows.
- Hiding a control is not access control: a visitor can call any route from
  the browser console. Treat the UI as affordance only.
- A route is owner-only only if the server refuses visitors, by
  `X-Imbue-Identity`. The proxies strip any copy a client sends and inject the
  real one, so a page cannot forge it.
- That refusal holds only against someone admitted to this one app. A
  whole-workspace visitor or visiting agent can message the chat agents or
  edit files, so no app-level check limits them.
- A request from inside the container has no identity header and reads as the
  owner, so a change a chat agent makes for a visitor is attributed to the
  owner, and a direct edit to a file is not logged. The access log covers
  requests made through the app, not everything.

Go through every route the app's API document lists, and check:

1. **Secrets.** A route that reveals a secret or a credential answers visitors
   403 on the server, the way the chat app's
   `system/apps/chat/imbue/chat/identity.py` does, and no other route reaches
   the same thing, including one that runs a command or touches files outside
   the app's data.
2. **Saved content.** Content a visitor can save is rendered safely, so it
   cannot run script in the owner's browser and act as the owner.
3. **Controls.** Controls a visitor should not casually use are hidden or
   de-emphasized for visitors where that makes sense, without claiming that
   protects anything.
4. **Who did what.** A change made through the app stores the requester's
   participant key; `email` and `agent_name` are for display only, never the
   key. When visitors can change anything, the app keeps an access log: one
   line per request that changed something, with the time, the participant
   key, whether it was the owner, and the route. Keep it under the app's data
   directory and bound it like any other store ("Bound disk growth" in
   `data-and-storage.md`). The share gateway's own access log (its README, "The
   access log") records every request but never who made it, so it does not
   replace this one.
5. **Claims.** The API document is what a visiting agent reads to learn the
   app (`build-app`'s "The app describes its own API"), so a route's
   description says when it is owner-only. Neither it nor your report claims
   more protection than the above.

If the task file or the user explicitly asks to restrict visitors, do it on
the server and say plainly that it holds only for people given that one app,
not a whole-workspace share.

Cover the server-side checks with tests through the test client, sending a
person's header (`{"owner": false, "user_id": "...", "email": "..."}`) and a
visiting agent's
(`{"owner": false, "agent_id": "...", "agent_name": "...", "granter": "..."}`):
an owner-only route answers both 403 and still works for the owner and for a
request with no header, a route that reads the identity answers 400 to a
header that does not parse, saved markup comes back inert, a change records
the visitor's participant key, and the access log gains its line. Assert the
guard with `imbue.app_sdk.app_testing`'s
`assert_request_guard_refuses_unknown_provenance` on one of the app's reads.

## Critical apps

The shell (`system/apps/system_interface`), the chat (`system/apps/chat`), the
terminal (`system/apps/terminal`), and any app whose `app.toml` says
`critical = true` reach you through the careful flow's handoff
(`op-update.md`, "Critical-app handoff"), where the lead built the change in a
worktree, previewed it to the user, and handed you the branch at approval, or
through a heal whose fix reaches one (`op-heal.md`, "Critical-app exception").
What differs for you:

- **Build every bundle at the npm workspace root** (`uv run --no-sync
  app-manifest ensure-frontends`), never one frontend alone: every app's
  bundle is built from the shared `system/libs/workspace_ui/` library, and
  the apply installs the bundles you built only when it finds every app's.
  Report your work_dir in your `done` body, so the lead can pass it to the
  apply as `--worker-tree`.
  The test gate selects its own checks from what changed; building every
  bundle is for the apply, whatever the gate ran.
- **Never drive `networkidle`** against a shell or chat instance in Playwright:
  both hold sockets open for as long as they run, so the wait never returns.
  Wait for the element you are about to read instead.
- **Verify against your own instance.** Boot it from your work_dir with
  `preview_app.py`
  (`.agents/skills/update-app/python/update_app_skill/preview_app.py up --app <name> --worktree
  <your work_dir> --private`) or the raw isolated-instance script, and reach it
  on its loopback port. `--private` registers no window (from a worktree the
  script refuses without it, since a window registered there is one nobody can
  open), and the instance still runs over copies of the user's live data. It
  boots the app alone, taking no `--with` siblings. The live app and its
  windows are the user's.
- The go-live is the lead's: the atomic update apply, after your `done`. You
  neither merge nor restart anything in the served tree.
