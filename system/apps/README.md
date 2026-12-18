# system/apps/

Apps: everything you can open as a window on the workspace's desktop. Each app is a folder
here -- the built-in ones ship with the template, and apps your agent builds for
you land here too (see the build-app skill). The top-level `apps` symlink
points at this folder.

Built-in apps:

- `system_interface/` - The special one: the workspace UI itself, the desktop
  the other apps' pages render in as windows, so it is an app that also serves
  as the workspace chrome. Do not use it as a template for new apps.
- `chat/` - The chat app: the agent harness UI, one page per chat, rendered
  inside a window's iframe at its own origin. The `chat` package (`chat-app`)
  follows the workspace's agent observer (the `agent-observer` program, one
  `mngr observe` per workspace), serves the chat pages and their API on port
  8010, and owns the provider accounts. Its frontend, the shell's, the
  Getting Started app's, the Onboarding checklist's and Files' are builds of
  one npm workspace (`system/package.json`) sharing the
  `system/libs/workspace_ui` library.
- `getting_started/` - The Getting Started page: the "Start something" intents
  and the "Start from a template" shelves (the published template catalog it
  fetches from `SYSTEM_INTERFACE_TEMPLATE_CATALOG_URL`, see `catalog/README.md`),
  each starting a chat with a seeded text through the shell's
  `shell:start-with-text`. It opens no window of its own: it opens as an
  ordinary window, where any app opens, from its shortcut or the launcher, or
  when the first conversation's "See what others have made" opens it. Served on
  port 8030 by the `getting-started` package.
- `onboarding_checklist/` - The Onboarding checklist: the five things worth
  trying in a new workspace on one small page, the done ones checked and
  crossed off (read from the `onboarding_activity` library,
  `system/libs/onboarding_activity/`), each showing where it is when clicked,
  or for connecting data asking the agent for help, or starting the desktop's
  tour. Its desktop shortcut and launcher row come right after the chat's;
  the shell opens it once the agent has worked for a while and as the tour
  ends, by the message type its manifest registers, and its window first
  shows at the bottom-left of the desktop, where its manifest's `[window]`
  table says.
  Served on port 8070 by the `onboarding-checklist` package; it stores nothing.
- `terminal/` - The terminal (ttyd over the web), including its named
  persistent sessions; a Python package with two entry points: `terminal-app`
  serves the wrapper pages (each frames one session's ttyd page) over the
  workspace's tmux sessions, and `terminal-pty` runs ttyd itself on its own
  internal origin.
- `terminal_pty/` - Only the manifest of that ttyd origin (`terminal-pty`,
  internal); the program that registers it is the `terminal-pty` entry point of
  `terminal/`.
- `files/` - Files: a Finder-like browser of the container's filesystem, opened
  at the workspace folder. Its `files-app` entry point runs a small server that
  serves the files, and the files shared from the user's computers, with a
  frontend from that same npm workspace.
- `screen/` - The Screen: the workspace's one streamed Linux desktop (Xorg, XFCE,
  PulseAudio and neko) as a window, with the control lease the human and the
  agents share, the `screen` command, and the browser (one Fortress Chromium on
  the Screen, the `browser` launch path, the fleet API and the CDP proxy agents
  drive it through, the `browser` command). Served on port 8090 by the
  `screen-service` package.
- `inbox/` - The inbox: the workspace's notifications, kept as its data under
  `data/.apps/inbox/` so that one sent while nobody is looking waits and one
  viewed anywhere clears everywhere. It has no window and is never stopped:
  senders inside the workspace post to it, and the owner's clients read and
  clear it through the shell's workspace route
  `/api/workspace/notifications/<version>/<operation>`. Its README holds the
  versioned contract, and `contract/v1/cases.json` its cases. Served on port
  8020 by the `inbox-app` package.
- `routines/` - Routines: everything that runs on a schedule (the routines
  library, `system/libs/routines/`), each with its health, next run and history,
  and run-now, on/off, reschedule and fix controls. Served on port 8050 by the
  `routines-app` package; it stores nothing of its own.
- `style_guide/` - Style Guide: the design system on one page, every colour
  token, type role and scale and every shared control of
  `system/libs/workspace_ui` in its variants, drawn by the library itself.
  Served on port 8060 by the `style-guide-app` package; it stores nothing.
- `system_monitor/` - System Monitor: how much CPU, memory and disk the
  workspace is using, on an overview and a view per resource: which chats
  (with their code helpers and tests) and apps use them, the busy stretches,
  which programs the memory guard stopped in the last 24 hours, and the state
  of the backups.
  Served on port 8040 by the `system-monitor` package; it keeps nothing on
  disk (its graphs come from the `resource_sampler` program beside the memory
  guard, `system/services/oom_priority/`).
- `datalib/` - The Datalib app: datalib's web UI (`datalib-http`) over the store
  the `datalib` skill writes. Not announced to users yet: its program is not in
  `system/supervisord.conf.d/` until that skill's install script copies it there,
  so the app is not listed until then.

Every app describes itself in an `app.toml` manifest beside its code: its
registered name, the display name users see, its icon, the launch paths the
desktop opens windows at, whether a desktop is given its shortcuts by itself
(`seeds_shortcuts`), its memory-shedding `priority`, whether it is `critical`, whether it
stops once no window shows it (`stop_when_no_windows`), whether its pages
listen to the microphone (`uses_microphone`), how its windows are drawn and
arranged (`[window]`: a compact title bar, whether they can be maximized, and
whether their page sets their height),
and the supervisord `program` that runs it (the schema is the `app_manifest` library
in `system/libs/`). An app runs as a supervised program (a `[program:*]` entry
in its own `system/supervisord.conf.d/<name>.conf`) that registers the manifest
and the app's port via `system/scripts/forward_port.py --manifest`, from its
program line or from inside its entry point once its socket is bound, and then
runs the app. Every built-in app's Flask app installs the request guard ahead of
its routes (`imbue.app_sdk.request_guard`, over `imbue.app_sdk.identity`, both in the app SDK): the
workspace's own browser is on loopback too, so a request it marks as a page of
another origin's is refused, and a request with no `X-Imbue-Identity` header is
the owner's only from loopback under a loopback `Host`.

A built-in app's manifest may also declare what belongs to the app *outside* its own folder.
`[[references]]` lists literal repo-root-relative files and directories the app
owns -- a skill that drives it, a script that launches it, a doc that describes
it -- each with an optional one-line `note` saying which of the app's surfaces
it uses; `[scope] exclude` lists gitignore-style globs that no review or test
pass considers, on top of the built-in ones (`system/vendor/**`, `data/**`,
`**/node_modules/**`, `**/dist/**`, `**/.venv/**`); `[wiring] programs` names
the supervisord programs the app owns beyond its own block and its
`<name>-<role>` sidecars (the Screen declares the four programs of its stack and its watcher). A reference may not point
inside the app's own directory (already implicit) or into another app's (that is
a `pyproject.toml` dependency), and every one must exist, which
`system/test_app_manifests.py` checks for every manifest in the tree. Together
with the app's directory and the supervisord blocks that run it, these make up
the app's footprint, which `app-manifest footprint <manifest>` writes out as a
scope file; `app-manifest references --for-path <path>` runs the lookup the
other way, from an owned path back to the app that claims it. Registration
ignores both tables, so a stale reference can never stop the app. An app with a
record (below) declares neither `[[references]]` nor `[wiring]`: what else in
the workspace uses it is listed in its record, its background programs are
`[[services]]` in its manifest, and its `[scope] exclude` globs are relative to
its own directory.

The built-in apps run from the workspace venv: each is named in the root
`pyproject.toml`'s `[tool.uv.workspace] members` and is also a root dependency
(so a sync without `--all-packages` keeps its entry point), shares the one
`uv.lock`, and has its program line exec its entry point from `.venv/bin`.
`uv sync --all-packages` (run by `system/scripts/build_workspace.sh`, and by the
update-self apply when a built-in app's `pyproject.toml` or `uv.lock` changes)
installs each here editable. Adding or removing a built-in app means editing
both root entries.

Every app the user's agents build here is instead a standalone uv project, not
a root member: its own `pyproject.toml`, `uv.lock` and `.venv` (a link beside
the uv cache), shared code through editable path sources, and a program line
that syncs its own project with `--locked` before it execs from its own
`.venv/bin`. A dependency it adds changes only its own lock, so it can never move
the chat's or another app's versions. The build-app scaffold sets this up, and
`.agents/shared/references/running-python.md` has the rules.

Such an app, and one installed from someone else's repository, has a record,
`system/config/apps/<name>.toml`, which is what tells it from a built-in app.
Everything it owns is inside its directory: its code, the skills it carries
(`skills/`), its routines (`routines/`), and its environment units (`env.d/`).
The files the workspace needs for it elsewhere are generated from its manifest
and its record by the `app-install` command, and never edited: one program
file per program under `system/supervisord.conf.d/`, which passes the app its
port in its environment, and a link under `.agents/skills/` to each skill it
carries. `system/libs/app_install/README.md` describes the command.

An app that needs a continuously running background component keeps that
service's code in its own folder here, named `<app>-<role>` in supervisord;
standalone background services live in `system/services/` instead.
