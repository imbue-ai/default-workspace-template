# Workspace app model: contracts

This file holds every cross-cutting schema, route, message, and file format the phase specs beside it rely on.
Each phase file links here rather than restating a shape, so the implementer never reconciles two copies.
The vocabulary is the glossary in [plan-workspace-app-model.md](plan-workspace-app-model.md), and the phase files are `phase_01_*.md` through `phase_11_*.md` plus [mngr_side_changes.md](mngr_side_changes.md).

Every rule below is normative and describes the current contract; where a phase file's account differs, this file is the truth.

## 1. Identifiers and addresses

- An **app name** obeys `system/scripts/forward_port.py`'s rule: lowercase alphanumeric or underscore runs joined by single hyphens, at most 32 characters, not `localhost` or `auth`, not `machine` (the registry row of the machine origin, which the workspace's boot writes), not the first label of a standalone supervisord program (`share`, `app`, `owner`, `vm`, `host`, `env`, `agent`, and `github` for the `github-sync` program enabling GitHub sync adds, which `system/test_app_manifests.py` keeps in step with the conf), not starting with `host-` or `agent-`.
- An **instance key** matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`.
  It is unique within its app and never changes for the life of the instance.
  Keys ride addresses, URLs, and JSON keys unencoded; a key never needs percent-encoding because its alphabet is URL-safe.
- An **address** is `app:<name>` for a single-instance app or `app:<name>?instance=<key>` for an instance.
  The parser splits at the first `?`, requires the remainder to be exactly `instance=<key>`, and rejects anything else.
  `app:<name>` for an app with `instances = true` is not an address of an instance; it names the app for `open` and `--action`.
- A **view id** is a project id (the slugified project name) or the literal `everything`.
- A **client id** names one person's view of the workspace in one browser. The shell derives it from the uuid the browser keeps in local storage under `si-client-id` and from who is signed in.
  Imbue Studio writes that uuid before the shell boots; what that constrains, and how the client id follows from it, is in the [desktop interface contracts](../desktop-interface/contracts.md), section 1.
- A **tab id** is `tab-<16 hex>`, minted when a page is first opened, carried in the `params` of every panel showing that page in a client's layout (section 6), and never reused.
- A **save id** is `save-<16 hex>`, minted by a window for each layout save it makes.

## 2. The manifest (`app.toml`)

Path: `system/apps/<package>/app.toml`, beside the app's code.
Parsed by the `app_manifest` library (section 14) with pydantic, `extra = "forbid"`.
A key the models do not declare, at any depth, fails a load in the strict mode, which the checks of a manifest this workspace is authoring pass: `app-manifest validate-manifest`, and `system/test_app_manifests.py` for every app not installed from someone else's repository.
A reader loads in the tolerant mode, `load_manifest`'s default, which logs the key as a warning and ignores it, so the manifest of an installed app written for a newer template than this workspace's still reads; every other rule holds in both modes.

| Field | Type | Required | Default | Rule |
|---|---|---|---|---|
| `name` | string | yes | | An app name (section 1). Must equal the `--name` passed at registration. |
| `display_name` | string | yes | | Non-empty, at most 64 characters. What users see. |
| `description` | string | no | absent | One non-empty line, at most 200 characters: what the app is for, in the person's terms. Shown wherever the app is described to an agent (the visiting-agent primer's apps table). |
| `api_schema_path` | string | no | absent | A path under the app's origin (the launch path rule: rooted, no query string, nothing to escape) that answers an OpenAPI 3.1 document describing the app's HTTP API, built from its routes by `imbue.app_sdk.api_schema.register_api_schema_route` (`/api/schema` by convention). Absent when the app serves no API of its own (ttyd, datalib-http). An app that declares it also declares `description`, which the document carries as its own; the app keeps a route table naming each route's request and response models (or the reason it exchanges no JSON), reads bodies through `imbue.app_sdk.routes.parse_request_body` and answers through `imbue.app_sdk.routes.model_response`, which fail a request the table does not describe; the app's tests assert all of this, and that every route's view has a docstring (the operation's summary), with `imbue.app_sdk.app_testing.assert_api_schema_describes_app`. |
| `icon` | string | unless `internal` | | Path relative to the manifest, `.svg`, validated by `forward_port.py`'s `validate_icon` at registration. |
| `instances` | bool | no | `false` | `true` exposes the instances API. |
| `instances_url` | string | no | the app URL | `http://127.0.0.1:<port>` or `http://localhost:<port>`; where the shell reaches the instances API. Only allowed with `instances = true`. |
| `critical` | bool | no | `false` | No Quit verb; never stopped or parked by the shell; snapshot-and-rollback target in the apply. |
| `uses_microphone` | bool | no | `false` | Whether the app's pages listen to the microphone; the shell delegates it, and the screen wake lock dictation holds on a phone, to the frames of an app that declares it, and to no other (the desktop interface's contracts section 2). |
| `window` | table | no | the standard window | How the shell draws the app's windows and what a person may do with them, each key optional and independent (the desktop interface's contracts section 2): `title_bar`, `"standard"` or `"compact"` (a small panel's bar: the icon and title at the left, the window controls, no window menu, and a smaller minimum size; `"preview"` is a preview frame's, which its registration writes), `can_maximize`, `true` or `false` (no maximize, snap, or fullscreen), `fits_content_height`, `false` or `true` (the page sets the window's height), and `opens_at`, `"cascade"` or `"bottom_left"`, with `open_width` and `open_height`, positive integers of CSS pixels (where and at what size a window first opens). Any app may declare it, a user-built one included. |
| `priority` | string | no | `"user"` | A key of `SERVICE_BANDS` in `oom_priority.bands`, or `user`. |
| `program` | string | no | `name` | The supervisord program that runs the app. |
| `internal` | bool | no | `false` | Hidden from every open surface. |
| `system` | bool | no | `false` | Part of the workspace itself rather than an app built on it: the minds Share tab lists it under a collapsed System group instead of offering it up front, and it can still be granted on its own. The share gateway admits a per-app grant on any app that is not `internal`, and only such a grant keeps a `stop_when_no_windows` app running. |
| `default_shortcut` | table | no | absent | `{action = "<id>", launch = "<id>"?, mode = "focus" \| "new"}`. `action` must be a declared action id, or `open` for a single-instance app. `launch`, optional, is the desktop interface's spelling: a declared launch path id, or `open` when the app declares none. |
| `actions` | array of tables | no | `[]` | Each `{id, label, params?}`; `id` matches `^[a-z0-9][a-z0-9-]{0,31}$` and is unique; `label` non-empty. `params` is an optional array of `{name, label, required}` describing the create body's `params` keys, for documentation and the New Tab page (an action with a `message` param is one the page can seed a first message into). Forbidden when `instances = false`. |
| `launch_paths` | array of tables | no | `[]` | Each `{id, label, path, params?}`: the paths the desktop interface opens windows at (`docs/system/blueprint/desktop-interface/contracts.md` section 2). `id` follows the action id rule, is unique, and is never `open` (reserved for the synthesized root launch path); `path` is rooted with one slash, carries no query string or fragment, and nothing a URL would escape; `params` is the optional `{name, label, required}` array naming the query parameters the shell may append. Declared beside `actions` until the desktop interface replaces the tabbed shell. |
| `launcher_rank` | integer | no | absent | At least 1. The app's place among the New Tab page's leading "Open new" tiles, lowest first; an app without one follows every ranked app. The built-ins declare 10 (`chat`), 12 (`onboarding-checklist`), 15 (`getting-started`), 20 (`files`), 30 (`screen`), 40 (`terminal`), 45 (`routines`), 50 (`system-monitor`). |
| `references` | array of tables | no | `[]` | Each `{path, note?}`. `path` is a literal repo-root-relative POSIX file or directory the app owns outside its own folder (no globs, no `.` or `..` segments, no empty segments, no trailing slash, no backslashes, never under `system/vendor/` or `data/`, and never through a symlinked directory, which git does not report diffs through) and is unique within the manifest. `note` is one non-empty line, at most 200 characters, saying why it belongs to the app and which surface it uses. Location rules below. Read for a built-in app only: an app the workspace built or installed lists these paths in its record instead (below). |
| `scope` | table | no | `{}` | `{exclude = ["<glob>", ...]}`. Each glob is gitignore syntax (non-empty, not absolute, no `.` or `..` segments, no empty segments, no backslashes, no leading `!` -- negation would re-include a built-in), relative to the repo root for a built-in app and to the app's own directory for an app the workspace built or installed (below). Globs that cover the app's own directory or one of its references whole are rejected when the footprint is computed. A hard denylist for the footprint, combined with the built-in excludes `system/vendor/**`, `data/**`, `**/node_modules/**`, `**/dist/**`, `**/.venv/**`, which are always relative to the repo root. |
| `wiring` | table | no | `{}` | `{programs = ["<program>", ...]}`: further `[program:*]` blocks under `system/supervisord.conf.d/` the app owns beyond its own and its `<name>-<role>` sidecars (the Screen declares the four programs of its stack and its `screen-watch` listener). Unique, never the app's own `program`; each must have a block there when the footprint is computed. Read for a built-in app only: an app the workspace built or installed declares its background programs in `[[services]]`, each run as `<name>-<role>` (below). |
| `message_handlers` | array of tables | no | `[]` | Each `{type, path}` or `{type, show, showing?, reload_when_raised?}`: a message type the app takes (a lowercase prefix, `:`, and a lowercase kebab-case name, unique within the manifest; the minds chrome and apps' pages send them alike), and either the route under its origin the shell posts each one to or the page of the app the shell shows for it (`docs/system/blueprint/desktop-interface/contracts.md` sections 2 and 5.6). These are the workspace's intent handlers; the reserved `handles` table they replace is gone, and is an unknown key like any other: a manifest that carries it fails the strict check, and a reader warns about it and ignores it. |
| `keybindings` | array of tables | no | `[]` | Each `{id, label, default_chords?}`: an action the keyboard can trigger in the app, which the shell's Keyboard shortcuts dialog lists for re-binding without the app running (`docs/system/blueprint/desktop-interface/contracts.md` section 2). |
| `theming` | table | no | `{mode = "tokens"}` | How far the app takes part in workspace themes (`docs/system/blueprint/workspace-themes/plan-workspace-themes.md` section 7). `mode` is `tokens` (built only from the shared components and the design tokens, so every theme styles it), `parts` (also marks elements with a look of its own as declared parts a theme may style), or `none` (only the window around it is themed). `parts`, allowed only with `mode = "parts"`, is an array of `{name, description}`: `name` matches `^[a-z][a-z0-9-]{0,47}$`, is unique within the manifest, and is marked `data-part="<app>.<name>"` in the app's pages; `description` is one non-empty line. |
| `preview` | table | no | the scaffold convention | How a throwaway instance boots for a preview (`PreviewSpec`): `command` (default: the program as its console script), `ports` (named free ports; `main` always), `env`, `args`, `copies` (repo-relative directories copied into the instance's scratch space, by key), `health_path` (default `/health`), `open_path` (default `/`), `open_path_takes_key`. `command`, `args`, and `env` values may carry `{port:<name>}`, `{copy:<key>}`, `{host}`, `{scratch}`, and `{registry}` (a copied registry with previewed siblings rewritten); `open_path` may carry `{key}` exactly when `open_path_takes_key`. A placeholder naming an undeclared port or copy fails validation. Absent, the table is `env = {<PACKAGE_UPPER>_PORT = "{port:main}", <PACKAGE_UPPER>_HOST = "{host}", <PACKAGE_UPPER>_DATA_DIR = "{copy:data}"}` over `copies = {data = "data/.apps/<name>"}`. |
| `version` | string | no | absent | The app's semantic version (`1.2.3`), written when the app is published. A major version is one an adopter must act on. |
| `verified_template` | string | no | absent | The template release (`minds-v1.2.3`) the publisher's workspace ran when this version was published. Guidance for an adopter, never a requirement. |
| `run` | table | no | the scaffold convention | How the app's main program starts: `command` (a script of a Python app's own project, or a command as given for an app with no project; default the app's `name`), `args`, and `env`. `command` is one word: the program's arguments go in `args`. `args` and `env` values may carry `{port:main}`, `{port:<name>}` for a port `ports` declares, and `{host}`, and nothing else, are single lines, and an `env` value may hold one kind of quote, not at either end, and no `;` or `#` after a space (supervisord reads one as the start of a comment). Absent, the program is the console script named after the app with `<PACKAGE_UPPER>_PORT` set to the app's port. `app-install` generates the app's supervisord program file from it. |
| `services` | array of tables | no | `[]` | The background programs the app owns, each `{role, command, args?, env?}` and run as the supervisord program `<name>-<role>`; `role` is lowercase letters and digits joined by single hyphens and is unique within the manifest. `app-install` generates one program file for each. |
| `ports` | array of tables | no | `[]` | The ports the app listens on beside its main one, each `{name, browser?, number?}`; `name` is lowercase letters and digits joined by single hyphens, unique within the manifest, never `main` and never a service's `role`. `app-install` allocates the number of each port of an app with a record, keeps it in the record's `[ports]` table, and passes it to the app's programs as `{port:<name>}`; with `browser = true` (a browser reaches the port) the app's main program registers it as the hidden registry row `<name>-<port name>`, which must itself be a name the registry accepts (32 characters at most). `number` fixes the port of an app with no record, which no user app is then given; that may be the app's main port, under a name of its own, when the app's own code registers it and no program file does. A manifest beside a record gives none. |
| `permissions` | array of tables | no | `[]` | Each `{scope, permission, note?}`: a latchkey permission an adopter will probably need to grant. Guidance written when the app is published. |
| `llm` | table | no | absent | `{method, note?}`, present when the app calls a model: `keyed` for an API key through the workspace's proxy, `keyless` for a subscription-backed CLI. |
| `environment` | table | no | `{}` | The system packages and global tools the app needs beyond its own project: `apt` (names), `npm_global`, `uv_tools`, `cargo_crates` (name to version), `cargo_default_toolchain`. The app's environment units are the files under its `env.d/`, not listed here. |
| `dependencies` | array of tables | no | `[]` | Each `{name, repo_url?}`: another app this app expects to find in the workspace. Advisory: nothing installs it. Names are unique. |
| `adaptation` | array of tables | no | `[]` | Each `{summary, resolution?}`: something an adopter must decide or rewire. |
| `publish` | table | no | `{}` | `{exclude = ["<glob>", ...]}`: gitignore-style globs, relative to the app's directory, left out of the snapshot the app publishes. |

A single-instance app (`instances = false`) has exactly one synthesized action, `open`, labelled `Open <display_name>`, which the shell adds when it reads the registry; the manifest never declares it.

`references` and `scope` describe the app for review, test, freshness, and publish passes; `forward_port.py` copies neither onto the registry row, so a bad reference can never stop the app from starting. The rules that depend on where the manifest sits are checked by `load_manifest(path, repo_root=...)` (and by `app-manifest validate-manifest` and `system/test_app_manifests.py`, which pass the real root): every referenced path must exist under the root, a reference inside the app's own `system/apps/<package>/` is rejected because that directory is already implicit, and a reference into any other `system/apps/<other>/` is rejected because an app-to-app dependency belongs in `pyproject.toml`, where it is already derivable. A manifest loaded from outside the `system/apps/<package>/app.toml` layout with no explicit root skips only those location checks; the value rules always apply. `app-manifest footprint` turns a manifest plus the supervisord program blocks under `system/supervisord.conf.d/` into the scope file those passes read, and `app-manifest references --for-path` is the reverse lookup from an owned path back to its app.

The three tables are read as above for a built-in app: one with no record. An app the workspace built or installed has a record, `system/config/apps/<name>.toml`, which `app-install` keeps, and is one self-contained directory that is installed into other workspaces, so its manifest says nothing about the workspace around it:

- `references` is not read. The record's `references` (each `{path, note}`) lists the paths elsewhere in this workspace that use the app, under the same value and location rules, checked when the footprint is computed; a record that breaks one fails its app's footprint, naming the record.
- `wiring` is not read. The app owns its own `program` and one `<name>-<role>` program per `[[services]]` entry.
- Each `scope` glob is relative to the app's directory, as a pattern in a `.gitignore` there would be (`seed/**` excludes `system/apps/<package>/seed/**`), so it can exclude nothing outside the app; globs that leave nothing of the app (`**`) are rejected.
- The footprint also holds what `app-install` keeps for the app outside its directory: the record, the generated program files, and the link `.agents/skills/<skill>` to each skill the app carries under `system/apps/<package>/skills/`. Such a skill is part of the app: `skill:<name>` names the app, and the reverse lookup names it for the link and for any path under the skill's real directory.

Built-in manifests:

| App | `critical` | `priority` | `default_shortcut` | launch paths | `preview` |
|---|---|---|---|---|---|
| `system_interface` | true | `system_interface` | none | none; also `internal = true` | `system-interface --preview --state-dir {copy:state}` over `copies = {state = "data/.state/system_interface"}`, `MINDS_APPS_FILE = "{registry}"`, health `/api/health` |
| `chat` | true | `chat` | `{launch = "root", mode = "focus"}`; also a `[pin]` (`/`, avatar, independent) and `suggestion_settings_path = "/api/settings/suggestions"` and `cloud_connections_path = "/api/cloud-connections"` and `chat_message_path = "/api/chats/{chat_id}/message"` and `first_run_provider_step_path = "/api/first-run/provider-step"` | `root` ("Chat" at `/`, param `draft` optional), `new` ("New Chat" at `/new`, params `account_id` optional: a signed-in account to launch on; `message` optional: the first message the chat sends once it runs) | `chat-app --secondary` over `copies = {data = "data/.apps/chat"}` (`CHAT_DATA_DIR`), health `/api/health`, opens on `/?chat={key}` |
| `terminal` | true | `terminal` | `{launch = "new", mode = "new"}`; also `window_closed_path = "/api/window-closed"` | `new` ("New Terminal" at `/new`, param `workdir` optional) | `terminal-app --no-register` over `copies = {store = "data/.apps/terminal"}`, a `{scratch}` state dir, and `MINDS_APPS_FILE = "{registry}"` (booted `--with terminal-pty`), health `/api/health` |
| `terminal-pty` | true | `terminal` | none | none; also `internal = true` and `program = "terminal-pty"`: ttyd on its own origin, framed by the terminal's wrapper page | `terminal-pty --no-register` over a `{scratch}` state dir, health `/` |
| `inbox` | true | `inbox` | none | none; also `internal = true`: a service with routes and no window, which senders inside the workspace post notifications to and the shell's workspace route relays the owner's calls to | `inbox-app` over `copies = {data = "data/.apps/inbox"}` (`INBOX_DATA_DIR = "{copy:data}"`), `INBOX_APP_PORT = "{port:main}"` and `INBOX_APP_HOST = "{host}"`, health `/api/health` |
| `getting-started` | false | `getting-started` | `{launch = "open", mode = "focus"}`; also `launcher_rank = 5` | none; the shell synthesizes `open` at `/` | `getting-started --no-register --state-dir {scratch}/state` over `GETTING_STARTED_PORT = "{port:main}"` and `GETTING_STARTED_HOST = "{host}"` (unregistered: it does not re-point the live row), health `/api/health` |
| `files` | false | `files` | `{launch = "new", mode = "new"}` | `new` ("New File Viewer" at `/home/user/workspace/`, param `path` optional) | the convention |
| `screen` | false | `screen` | `{launch = "screen", mode = "focus"}`; also `launcher_rank = 30`, `stop_when_no_windows = false`, `[wiring] programs` naming its stack's four programs and `screen-watch`, and `[[message_handlers]] type = "open:url", path = "/api/open-url"` | `screen` ("Screen" at `/`), `browser` ("Browser", POST `/launch/browser`, param `url` optional) | the convention |
| `system-monitor` | false | `system-monitor` | `{launch = "open", mode = "focus"}`; also `launcher_rank = 50` | none; the shell synthesizes `open` at `/` | `SYSTEM_MONITOR_PORT = "{port:main}"` and `SYSTEM_MONITOR_HOST = "{host}"`, no copies (it stores nothing) |
| `routines` | false | `routines` | `{launch = "open", mode = "focus"}`; also `launcher_rank = 45` and a `[[message_handlers]]` `type = "minds:show-routine", show = "/{routine_id}"` | none; the shell synthesizes `open` at `/` | `routines-app` (the program's name, the default, is the routines library's command line) over `ROUTINES_APP_PORT = "{port:main}"`, `ROUTINES_APP_HOST = "{host}"` and `ROUTINES_APP_PREVIEW = "1"` (read-only over the live state: it refuses every change with `403`), no copies (it stores nothing) |

The chat, terminal, inbox, Screen, Getting Started, System Monitor, Files, and Routines declare `system = true`: each is part of every workspace rather than an app built on it, so the share panel lists it under System and the desktop app's home screen does not count it among the workspace's own apps.

Every built-in except the shell, the terminal's pty and the inbox points `icon` at an `icon.svg` beside its manifest; those three are `internal` and have none.

## 3. The registry (`data/.state/apps.toml`)

Written only by `system/scripts/forward_port.py`, which is stdlib-only: `tomllib` to read and a private writer that emits the flat shape below.
The writer supports exactly the value types the registry uses: strings (emitted as basic strings with `\\`, `"`, and control characters escaped), booleans, integers, and arrays of inline tables whose values are strings, booleans, or arrays of strings.

Each `[[apps]]` row:

| Key | Source | Notes |
|---|---|---|
| `name`, `url`, `label`, `icon`, `internal`, `program` | the registration (`name`, `icon`, `internal`, and `program` from the manifest when one is given) | `label` is the unguessable origin label, minted at first registration, and is never an identifier. |
| `display_name` | manifest, or `--display-name` | Absent unless one was given; the shell then uses `name`. |
| `description` | manifest | Absent unless the manifest declares one. |
| `api_schema_path` | manifest | Absent unless the manifest declares one; the share gateway's primer links `https://<label>.<domain><api_schema_path>` for the app. |
| `instances` | manifest | Absent reads as `false`. |
| `instances_url` | manifest | Absent reads as `url`. |
| `critical` | manifest | Absent reads as `false`. |
| `system` | manifest | Absent reads as `false`. |
| `priority` | manifest | Absent reads as `user`. |
| `default_shortcut` | manifest | Inline table `{action, launch?, mode}`. |
| `actions` | manifest | Array of inline tables `{id, label, params?}`; `params` is the array of the manifest's param names, present only when there are any. |
| `launch_paths` | manifest | Array of inline tables `{id, label, path, params?}`; `params` as for `actions`. |
| `launcher_rank` | manifest | Integer; absent reads as none. |
| `window` | manifest | Inline table of the `[window]` keys the manifest gives (`title_bar`, `can_maximize`, `fits_content_height`, `opens_at`, `open_width`, `open_height`); an absent table or key reads as its default, and a key in it the reader does not know is ignored. |
| `keybindings` | manifest | Array of inline tables `{id, label, default_chords}`; absent reads as none. |

`forward_port.py --manifest <path> --url <url>` reads the manifest with `tomllib`, validates `name` (must match the manifest), reads and validates the icon file, and upserts the row with every field above; `--name` may be given and must then equal the manifest's name.
`--name --url` without `--manifest` is the manifest-less registration, with `--internal`, `--no-icon`, `--program`, `--display-name`, and `--icon-file` for the fields a manifest would carry; a pre-manifest app registers this way. `--display-name` is refused when it breaks the rule the shell applies on read, since such a row is skipped rather than shown.
`--remove` deletes the row.
The script validates only what it copies from files; the shell validates every row against the `RegistryRow` model on read and logs and skips a row that fails, so a hand-edited registry degrades to a missing app rather than a crashed shell.

The shell's services event writer announces each row's `name` (as `service`), `url`, `label`, `icon`, `display_name`, `system`, and `internal`; the minds side reads only the event. Its Share tab never lists an app announced `internal`, lists one announced `system` under its System group, and offers the rest up front.

## 4. The instances API

Served by every app with `instances = true`, at the app's `instances_url`, over loopback, and called only by the shell.
JSON in and out; every error body is `{"detail": "<message>"}`.

### 4.1 The instance record

```json
{
  "key": "terminal-2",
  "url": "/?session=terminal-2&tab={tab}",
  "title": "Terminal 2",
  "status": "idle",
  "lifetime": "explicit",
  "last_active": "2026-09-02T14:11:02.824Z",
  "renameable": true,
  "stoppable": true
}
```

- `url` is a path under the app's origin, starting with a single `/` (never `//`, which a browser would read as another host), at most 2048 characters, with no control characters.
  It may contain the literal `{tab}` once; the shell replaces it with the tab id of the tab that opens it.
  Every other character is emitted as the app wrote it.
- `status` is one of `working`, `idle`, `attention`, `stopped`, `error`.
- `lifetime` is `explicit` (exists until deleted) or `referenced` (the shell deletes it when no project tab set and no client layout references its address).
- `last_active` is an RFC 3339 UTC timestamp or `null`.
- `renameable` says whether `POST /_instances/<key>/rename` is accepted.
- `stoppable` says whether `POST /_instances/<key>/stop` and `.../start` are accepted: the app can end what backs this one instance (a chat's agent, a terminal's session) while keeping the instance, and bring it back. Absent reads as `false`.
- `title` is non-blank after trimming surrounding whitespace and at most 256 characters; a rename body that breaks this is a bad title.

### 4.2 Routes

| Route | Request | Response | Errors |
|---|---|---|---|
| `GET /_instances` | | `200 {"instances": [record, ...]}` | `503 {"detail"}` while the app is initialising |
| `POST /_instances` | `{"action": "<id>", "params": {...}}` | `201 {"instance": record}` | `400` unknown action or bad params, `409` the app cannot create now (with a detail the shell shows verbatim), `503` initialising |
| `DELETE /_instances/<key>` | | `204` | an unknown key is `204` (idempotent); `503` initialising |
| `POST /_instances/<key>/rename` | `{"title": "<text>"}` | `200 {"instance": record}` | `400` not renameable or bad title, `404` unknown key, `409` title collision |
| `POST /_instances/<key>/location` | `{"path": "<path>"}` | `200 {"instance": record}` | `400` bad path or the app does not track location, `404` unknown key, `409` the app cannot navigate there now, `503` initialising |
| `POST /_instances/<key>/stop` | | `200 {"instance": record}`, the record now `stopped`; idempotent | `400` not stoppable, `404` unknown key, `409` the app cannot stop it now (with a detail), `503` initialising |
| `POST /_instances/<key>/start` | | `200 {"instance": record}`; idempotent for a live instance | `400` not stoppable, `404` unknown key, `409` the app cannot start it now (with a detail), `503` initialising |

`path` obeys the same rule as `url`, minus the placeholder: rooted with a single slash, at most 2048 characters, no control characters; or, for an app that navigates to other sites' pages, an absolute `http` or `https` URL with a host, at most 2048 characters, with no whitespace and no control characters (the URL form is stricter than the path form by the whitespace rule).
Each app takes the form that fits it and answers `400` for the other.
An app that accepts a location stores it as the instance's `url` (with the `{tab}` placeholder re-added if the app uses one) and nudges; an app that navigates to it keeps its instance `url` as it was and records the destination in its own state.
A `<key>` that fails the key rule of section 1 is `400` on every keyed route, `DELETE` included, before the app is consulted; the shell only ever sends keys it listed, so this names a caller bug rather than an absent instance.
A body that is not a JSON object, or not the route's shape, is `400`; the instances API reads bodies regardless of the request's content type.
Every mutating route, `DELETE` of an unknown key included, nudges the shell; the shell coalesces, so a spurious nudge costs one refetch at most.

### 4.3 Per-app behaviour

| App | Key | `url` | `title` | `status` | `lifetime` | `renameable` | Create | Delete | Location | `stoppable`, Stop, Start |
|---|---|---|---|---|---|---|---|---|---|---|
| terminal | the allocated `terminal-<N>` (a hand-made tmux session lists under its own name); a key never changes, and the app matches a remembered terminal to its live session by tmux's session id together with the session's creation time (an id is unique only for one server's lifetime, and a container restart's server hands the same ids out again), so a session renamed inside tmux keeps its key; the name fallback for a record whose own session is gone never claims a session another terminal holds by id | `/?session=<key>&tab={tab}`, the terminal's wrapper page, which frames `/?arg=_&arg=session&arg=<key>&arg=<tab>[&arg=<workdir>]` on the internal `terminal-pty` origin (the leading `_` lands in `$0` of the `bash -c` dispatch snippet; `workdir` rides as the last argument for every terminal created through `new`: the one the create gave, else the directory the app runs from; a hand-made session's record holds none, so its pty URL carries none) | the stored title, else `Terminal <N>` for `terminal-<N>` and any other name verbatim; a rename changes the title alone, and neither the key nor the tmux session name | `idle`, or `stopped` when the store holds the terminal and tmux has no session for it (the user stopped it, or the app could not recreate it) | `explicit` | true | allocates the lowest free `terminal-<N>`, creates the tmux session at once (`new-session -d`, running the login shell in the `terminal-session` memory band) and records it with the session id and creation time; `params.workdir` optional. At startup the app recreates the session of every remembered terminal tmux lost, except one the user stopped | kills the session and drops the record | `400` | true for every terminal; stop kills the session and keeps the record as stopped (a hand-made session gains a record), start recreates the session in the record's workdir; a live terminal's start is a no-op |
| files | `files-<N>` | the stored path | `File Viewer <N>` | `idle` | `referenced` | false | allocates the lowest free number, stores `params.path` or `/` | drops the record | records the path | false: nothing backs a file viewer, so stop and start are `400` |
| chat | chat id (the id of the chat's first agent), or `<chat-id>.<agent-id>.<session-id>` for a subagent view of one of the chat's agents; one key per chat, listed from its active agent, and never an archived member of a chat (the chat record names it) | `/<key>` | the chat's display name; `Subagent: <description>` for a subagent (the session id when the create gave no description); the minted display name for a provisional instance (`New chat` when there is none yet) | a dead lifecycle (stopped or done; unknown is not evidence of death and counts as alive) `stopped`; else pending permission `attention`; else thinking or tool-running `working`; else `idle`; a provisional chat by its phase: `attention` while it waits for an account, `working` while its create runs, `error` when the create failed; subagent `idle` | `explicit` for agents, `referenced` for provisional and subagent instances | true for agents, false otherwise | `new` mints the chat id and a provisional record: with `account_id`, or with any signed-in account (the most recently used), the create starts at once; with nothing signed in the chat waits for an account and its page shows the provider chooser, whose sign-in launches it under the same id (`POST /api/chats/create` with `chat_id`); a failed create keeps the record in the `failed` phase with the reason, and the page can try again on the same account; `subagent` requires `parent` (a listed chat) and `session`, takes an optional `description`, keys the view on the chat's active agent, and returns an existing record when one exists | `mngr destroy --force` naming every agent of the chat, archived members included, then the chat's record; drops the record for a subagent; drops a provisional chat that is waiting for an account or failed, and is a no-op for a create in flight | `400` | true for an agent, false for a provisional or subagent instance; stop is `mngr stop` (the chat's transcript and name stay, and the record answers `stopped` at once), start is the in-process ensure-started path a send takes to revive a stopped agent; stop, start, and rename answer `409` while the chat is moving to another agent (its status is then `working`, or `error` when the new agent could not be started) |

The chat's `GET /api/health` (section 5) additionally carries `agent_events`, `{"is_stream_healthy": bool, "detail": "<text>"}`: whether agent lifecycle events from the workspace's `agent-observer` program are actually reaching this chat instance. `status` stays `ok` whatever it says (the update apply's pre-flight boot polls the route on a chat that follows nothing); the instances API's `503` until the first full snapshot is folded is what says the app is not usable yet, and a chat whose observer died mid-run keeps serving its last known list with `is_stream_healthy` false and the reason in `detail`.

## 5. Shell routes apps and scripts call

All routes below are on the shell (`MINDS_WORKSPACE_SERVER_URL`, default `http://127.0.0.1:8000`).

| Route | Caller | Request | Response |
|---|---|---|---|
| `POST /api/apps/<name>/changed` | any app, loopback only | empty | `204`; unknown name `404` |
| `POST /api/tabs/<tab_id>/instance` | an app, loopback only | `{"app": "<name>", "key": "<key>"}` | `204`; unknown tab `404`; app mismatch with the tab's address `400` |
| `POST /api/client-activity` | the chat app on a send; the shell itself on a view switch | `{"client_id", "device_kind", "view_id", "kind": "message" \| "view_switch", "app"?, "key"?, "text"?, "from_view_id"?}` | `204` |
| `GET /api/health` | probes | | `200 {"status": "ok", "is_frontend_built": bool}`; the chat's answer additionally carries `agent_events` (section 4.3) |
| `GET /api/updates/pending` | the browser; the update-app careful flow | | `200 {"notice": notice \| null}`: the update notice, or `null` when no rollback point is kept |
| `POST /api/updates/pending/confirm` | the browser ("Everything seems good", or Close on a settled notice) | empty | `204` after `update_self.py confirm-last` dropped the record, and the kept copies with it when no rollback ran on the point (a failed rollback's copies stay for an agent); `409` when none is kept; `500` naming the script's failure; a preview shell `403` |
| `POST /api/updates/pending/rollback` | the browser ("Roll back") | empty | `202` once `update_self.py rollback-last`, started detached (its output goes to `data/.state/update-apply/rollback-last.log`), has written its first progress into the record, so a second window's press reads that progress rather than starting a second script (launches are serialized); `409` when none is kept, one is already running, the point was already taken back, or the script refused (a dirty tree, an apply in flight; the detail is the script's last line); `500` when the script could not be started or wrote no progress within 30s; a preview shell `403` |

The update notice is `{"merge_sha", "applied_at", "driven_by", "apps", "programs", "needs_system_services_restart", "progress", "outcome"}`: the record an apply run with `--keep-rollback-point` leaves at `data/.state/update-apply/last-good.json` (section 17), less its rollback target and copies. `apps` are the apps included in the rollback (each critical app whose program or bundle the apply changed, and every other app of the harden pass the apply landed), conservatively including both chat and shell when a frontend apply replaces both bundles (the shell's one top banner names them, since a rollback takes them back together; an empty list, an apply that changed how the workspace starts and no app, the banner words as the workspace), `programs` what a rollback restarts, `progress` what a running rollback is doing, and `outcome` how it ended; a notice with an `outcome` is settled and only closes.

`POST /api/apps/<name>/changed`, `POST /api/tabs/<tab_id>/instance`, `POST /api/client-activity`, and `POST /api/layout/broadcast` are loopback-only and reject non-loopback peers with `403`; `GET /api/health` is not.

The shell coalesces `changed` nudges per app: the first nudge starts a 250 ms window, one refetch runs when it closes, and a broadcast follows only when the fetched list differs from the last broadcast list for that app.
The reconciliation sweep refetches every running app's list every 30 seconds.
An app whose fetch fails keeps its last known list with every instance's status rewritten to `error`; an app supervisord reports stopped keeps its last known list with status `stopped`.

## 6. Shell routes the browser calls

Page and app routes: `GET /` and the SPA catch-all, `/assets/<path>`, `POST /api/apps/<name>/stop`, `POST /api/apps/<name>/start`, `POST /api/apps/<name>/quit` (the app-level verbs, supervisord via the shell; the menus offer Quit alone, on a single-instance app's tab and on the rail's per-app row menu for every stoppable app, and stop and start stay for agents), `/api/ws`.
`/plugins/<basename>` is the chat app's route, served from the chat's own origin; the shell has none.
`POST /api/layout/broadcast` is the agent-facing op route of section 12 (loopback only).

Instance verbs are relayed by the shell, so browsers never reach an `instances_url`:

| Route | Request | Response |
|---|---|---|
| `POST /api/apps/<name>/instances` | `{"action", "params"}` | the app's response, status and body passed through; `503 {"detail"}` when the app is unreachable |
| `POST /api/apps/<name>/instances/<key>/delete` | | passthrough |
| `POST /api/apps/<name>/instances/<key>/rename` | `{"title"}` | passthrough |
| `POST /api/apps/<name>/instances/<key>/location` | `{"path"}` | passthrough |
| `POST /api/apps/<name>/instances/<key>/stop` | | passthrough |
| `POST /api/apps/<name>/instances/<key>/start` | | passthrough |

After any successful relay the shell refetches that app's list immediately rather than waiting for the nudge.
A successful delete also drops the address from every project tab set and every client layout (seeds included) and broadcasts the writes; it is the only thing that removes an address from them.
An address its app merely does not list keeps its tabs: a window shows it as unavailable, loads no page for it, and loads the page again once the app lists it.

A preview shell (`system-interface --preview`, booted by `preview_app.py` over a seeded copy of the live state directory and a copied registry whose rows for previewed sibling apps point at their previews) is the real desktop with one app swapped. Everything that edits its own copy of the state or reaches only its own windows stays live -- opening, placing, and closing windows, a refresh, the interface reload, the avatar -- and a window it opens frames whatever app the copied registry names: a sibling booted with `--with` gets its preview, an app that was not previewed the live one. The verbs whose effect would land on the live workspace are refused: `POST /api/apps/<name>/stop`, `POST /api/apps/<name>/start`, and `POST /api/apps/<name>/quit` (supervisord is the live workspace's), the update notice's confirm and rollback (section 5), and the embedder-message relay `POST /api/embedder-messages` (the copied registry names the live app of every sibling not previewed), each with `403 {"detail": "This is a preview of a proposed change; it cannot change the live workspace."}`. Its page carries the meta tag `system-interface-preview` (content `true`) and never the staleness tag; the frontend reads the tag and offers no Quit (the store's `canStopApp` answers no in a preview) and relays no message from the Imbue Studio chrome.

Projects and views:

| Route | Request | Response |
|---|---|---|
| `GET /api/projects` | | `{"projects": [project, ...]}` |
| `POST /api/projects` | `{"name", "color", "glyph"}` | `201 project` |
| `POST /api/projects/<id>/settings` | `{"name", "color", "glyph"}` | `200 project` |
| `POST /api/projects/<id>/delete` | | `200 {"fallback_view_id"}` |
| `POST /api/projects/<id>/tabs` | `{"address"}` | `200 project`; idempotent |
| `POST /api/projects/<id>/tabs/remove` | `{"address"}` | `200 project` |
| `POST /api/projects/<id>/shortcuts` | `{"app", "action", "mode"}` | `200 project`; replaces the entry for `(app, action)` |
| `POST /api/projects/<id>/shortcuts/remove` | `{"app", "action"}` | `200 project` |
| `GET /api/layouts/<view_id>?client=<client_id>&device=<device_kind>` | | `200 layout` (the client's own, else the seed for its device kind, else `{"dockview": null}`); `device` names the seed for a client the shell has no record of yet |
| `POST /api/layouts/<view_id>` | `layout` plus `client_id`, `save_id`, `base_updated_at` | `200 {"updated_at"}`, the stamp written (the window's next `base_updated_at`), `null` when the body equalled the stored arrangement and nothing was written or broadcast; `409 {"detail"}` when the stored layout's `updated_at` is newer than `base_updated_at` (the window refetches and applies the stored one) |
| `GET /api/clients` | | `{"clients": [client, ...]}`; a window reads its own record here on boot to learn its active view |
| `GET /api/inventory` | | the inventory document (section 9) |
| `GET /api/templates-catalog` | | the New Tab page's template catalog: `200 {"catalog": {"generated_at", "templates": [template with "thumbnail_url" resolved to an absolute URL, ...], "shelves": [{"key", "title", "slugs"}]}, "is_stale": bool}` (`is_stale` when the shell is answering its last good copy because the fetch failed); `200 {"catalog": null, "is_stale": false}` when no catalog URL is configured; `503 {"detail"}` when nothing could be loaded. The document, its URL, and its cache are described in `catalog/README.md` and `docs/system/blueprint/new-tab-page/plan-new-tab-page.md` |

`project` is `{"id", "name", "color", "glyph", "tabs": [address], "shortcuts": [{"app", "action", "mode"}]}`.
`layout` is `{"dockview": <dockview JSON>, "device_kind", "updated_at"}`.
What each panel shows lives only in the `params` dockview keeps on the panel, at `dockview.panels.<panel_id>.params`: `{"kind": "instance", "address", "tabId", "lastFocusedMs"}` for a tab showing an instance, `{"kind": "launcher"}` for a New Tab page. `tabId` is the page's id (`tab-<16 hex>`), minted by the panel that first opened the page and shared by every panel showing it; for that first panel it equals the panel id. `lastFocusedMs` is epoch milliseconds the panel was last the active one, 0 for never. There is no second copy of a panel's identity beside the document, so nothing can fall out of step with it; a file or a save body from before this rule, which carried a `tabs` block, is folded into the panels' params on read.
`client` is `{"id", "device_kind", "active_view", "last_seen", "is_connected"}`; `is_connected` says whether any window of the client holds the WebSocket right now.
`base_updated_at` is the `updated_at` of the layout the window last fetched or last saved successfully, `null` for a view it has only ever seen empty.

Everything (`view_id = everything`) accepts layout reads and writes and rejects every project route with `404`.

## 7. Shell state files

All under `data/.state/system_interface/`, written atomically (temp file plus rename) under one process-wide lock.

- `projects.json`: `{"version": 1, "projects": [project, ...]}` in creation order.
- `layouts/<view_id>/<client_id>.json`: a `layout` (section 6).
- `layouts/<view_id>/seed.<device_kind>.json`: a `layout`; rewritten on every save a browser of that device kind makes.
  The shell's own writes (an agent op, a tab rebind, a deleted address) never copy a client's layout over a seed: a delete or a rebind edits the seed files directly, and an agent op edits only the target client's file.
  An op on a view the client has no file for first materializes the client's copy from the seed of its device kind.
- The client layout file is the truth of the arrangement: the browser writes it through the save route for the user's own gestures, and the shell writes it for agent ops and its own bookkeeping, and every write is followed by a `layout_updated` broadcast (section 8).
- `clients.json`: `{"version": 1, "clients": {"<client_id>": {"device_kind", "active_view", "last_seen"}}}`.
- `migrated.json`: written by the migration (section 16): `{"version": 1, "migrated_at", "source": "<old layout dir>"}`.

A client unseen for 90 days is dropped from `clients.json` together with every `layouts/*/<client_id>.json`, by a sweep that runs at shell start and daily.

## 8. The WebSocket

Route `/api/ws`, one connection per window.

Inbound (browser to shell):

| Type | Payload |
|---|---|
| `client_state` | `{"client_id", "device_kind", "active_view", "previous_view"}`; sent on connect and on every view switch; the shell records `active_view` and `last_seen` and logs a `view_switch` activity when `previous_view` differs |

Outbound (shell to browser):

| Type | Payload | When |
|---|---|---|
| `apps_updated` | `{"apps": [app, ...]}` | on connect, and whenever any app's row, liveness, or instance list changed (the whole inventory, diffed before sending) |
| `projects_updated` | `{"projects": [project, ...]}` | on connect and after any project write |
| `layout_updated` | `{"view_id", "client_id", "save_id"}` | after any write of a client layout (a browser's save, an agent op, a tab rebind, a delete); the shell mints the save id of its own writes; a window applies it only when `client_id` is its own, the view is the one it shows, and `save_id` is not one it minted, and then only when the fetched `updated_at` differs from the one it holds |
| `active_view_changed` | `{"client_id", "view_id"}` | after a `client_state` report or a `load` op (or an op's `--view`) changed the client's stored active view; never when the report names the view already stored; the other windows of that client switch and report back without a previous view |
| `tab_rebound` | `{"client_id", "view_id", "tab_id", "address"}` | after `POST /api/tabs/<tab_id>/instance`; the owning client re-addresses that tab, adds the address to the view's tab set through the projects route, and saves |
| `layout_op` | `{"op", "args", "requester", "target_client_id"}` | only the four transient verbs of section 12 (`maximize`, `restore`, `refresh`, `reload_system_interface`); `requester` is the address of the instance that posted the op (its own chat), `""` when unknown, and is what `self` resolves to; `target_client_id` names the client whose windows apply it, `null` for the two machine-wide forms |
| `update_notice_changed` | `{"notice": notice \| null}` | on connect, and whenever the kept rollback point's record (section 17) is written or removed and reads differently: an apply kept it, a rollback's progress and outcome, a confirm cleared it; `notice` is the document of section 5's `GET /api/updates/pending` |

`app` is `{"name", "display_name", "icon", "label", "url", "internal", "program", "critical", "instances_url", "has_instances", "actions": [{"id", "label", "params": [name, ...]}], "default_shortcut", "launcher_rank", "is_running", "is_listed", "instances": [record, ...]}`.
`is_listed` is false until the app's instances API has answered a list once (a single-instance app's synthesized record counts): a client shows a tab as unavailable only when its address is missing from a list that has arrived, never from the empty seed, and treats nothing as missing before its first non-empty `apps_updated`.
A single-instance app carries one synthesized record: key `""`, url `/`, title `display_name`, status `idle` while running and `stopped` otherwise, lifetime `explicit`, renameable `false`, stoppable `false` (the app-level Stop and Start are its verbs).

The shell's socket carries nothing about chats.
The chat pages read `/api/ws` on the chat's origin, which sends `chats_updated` (one `ChatSnapshot` per chat, its agent-level facts under `active_agent`, with the main chat's id, whether a first-run chat is still following its tree as `is_first_conversation_pending`, and whether the message that ended that tree was an older welcome's pick "See what Studio can do", as an older build recorded it, as `is_tour_asked_by_first_conversation`), `provisional_chat_created` (a provisional chat's record, its held sends as the page draws them -- the words without the author prefix, and who sent them -- sent again when its phase changes) and `provisional_chat_completed` (`{"chat_id", "success", "error"}`; `success` false with a reason is a failed create, false with `null` a chat discarded before it launched, which also carries `held_sends`, the messages dropped with it in the order held, and is replayed for 15 minutes to a page that connects later, after the provisional records and before the chat list).
The arrangement ops `open`, `focus`, `split`, `close`, and `move` never travel on the socket: the shell applies them to the layout file and the file's `layout_updated` is what the windows see.

## 9. The inventory document

`GET /api/inventory` returns:

```json
{
  "projects": [project, ...],
  "everything": {"id": "everything", "tabs": [address, ...]},
  "apps": [app, ...],
  "clients": [client, ...]
}
```

`everything.tabs` is every address of every listed instance, apps in registry order, instances in list order.
The document also carries `is_preview`, whether the answering shell is a preview (section 6).
`clients` is every stored client record (section 7's retention), each carrying `is_connected` and additionally `docked`, the addresses in that client's layout of its active view.

## 10. The browser-side contract (`app_contract.js`)

Served by the shell at `/_static/app_contract.js` with `Access-Control-Allow-Origin: *`, as an ES module. The desktop interface has every app serve that same built file at `/_static/app_contract.js` from its own origin (`docs/system/blueprint/desktop-interface/contracts.md` section 7): a module import carries no cookie, and the desktop client's forwarder and the share gateway refuse it across origins.
Source: `system/libs/workspace_ui/src/app_contract.ts`, built by the shell's frontend as a separate library entry so the served file has no other imports.
Exports: `connectToShell({onHandshake, onShown, onHidden, onCloseRequest, onNavigate?, capabilities?})` returning `{focused(), location(path, title), open(address), openPath(path, ifPresent)}`.
The `onNavigate` handler, the `capabilities` declaration, the `title` of a location report, and `openPath` are the desktop interface's additions (`docs/system/blueprint/desktop-interface/contracts.md` section 7); the shell of this model ignores the messages it does not know (`shell:capabilities`, a path-form `shell:open`, the `title` of a location) and never sends `shell:navigate`.

Trust: the shell accepts a message only when `event.source` is the `contentWindow` of an iframe it created and `event.origin` is in the workspace origin family (the same regex the minds chrome uses); the module accepts a message only when `event.source === window.parent`.
Unknown types are ignored; shipped types never change meaning.

| Direction | Type | Payload |
|---|---|---|
| shell to app | `shell:handshake` | `{"clientId", "deviceKind", "viewId", "address", "tabId"}`; sent after every `load` event of the frame, and again whenever the tab or view showing the page changes (a page outlives the pane that showed it) |
| shell to app | `shell:shown` / `shell:hidden` | `{}` |
| shell to app | `shell:close-request` | `{}` |
| shell to app | `shell:navigate` | `{"path"}`; desktop interface only, sent to a page that declared `navigation: true` |
| shell to app | `shell:theme` | `{"theme", "revision", "isPreview"}`; desktop interface only: the workspace theme the page wears, sent after the handshake and on every change, with `isPreview` true for an unsaved Desktop-settings choice the page wears but does not remember (`docs/system/blueprint/workspace-themes/plan-workspace-themes.md` section 5.3); `connectToShell`'s `onTheme(theme, revision, isPreview)` receives it |
| shell to app | `shell:keybindings-changed` | `{}`; desktop interface only: somebody changed a keybinding, and the page re-fetches its own backend's `GET /api/keybindings/me` (`docs/system/blueprint/desktop-interface/contracts.md` section 7); `connectToShell`'s `onKeybindingsChanged()` receives it |
| app to shell | `shell:capabilities` | `{"navigation"}`; sent once on connect; this model's shell ignores it |
| app to shell | `shell:focused` | `{}` |
| app to shell | `shell:location` | `{"path", "title"}`; the shell resolves the frame to its tab, remembers the path as that tab's last reported path, and relays it to the owning app's location route; this model's shell ignores `title` |
| app to shell | `shell:open` | `{"address"}`; the address must name the posting frame's app; the shell docks the instance beside the posting tab, or focuses the tab already showing it in this client, and titles the tab from the inventory. The desktop interface's form, `{"path", "ifPresent"}`, is ignored by this model's shell |

The shell clears the tab's last reported path when it points the frame at a url itself; a page's own navigation, and the report it posts while loading (before the frame's `load` event), leave it standing.
The shell reloads a docked tab's frame when the instance's listed `url` differs from the tab's last reported path (with `{tab}` substituted), which is what makes an agent's `replace-url` land and a page's own reports inert.

The dufs frontend carries an inline beacon posting `{"type": "shell:location", "path": ..., "title": ...}` to `window.parent`; the vendored asset (`system/apps/files/assets/index.js`) lies outside the ratchet's scan of the shell frontend and the shared library.
The vendored ttyd client carries a focus listener for `ttyd-focus`, a payload-free message the shell posts into the focused window's frame from `terminalFocus.ts`, which the shell's ratchet allowlists; the terminal's wrapper page passes it on to the `terminal-pty` frame it nests, and an app page receives it through the app contract's `onFocusRequest` (`docs/system/blueprint/desktop-interface/contracts.md` section 7).

## 11. The embedder relay

In the shell's embed module: a `message` listener that forwards any message whose `type` starts with `minds:` from a child frame in the workspace origin family to `window.parent` unchanged, and forwards any message from `window.parent` to every child frame the shell created, unchanged.
The shell keeps the chrome's last `minds:embedder-capabilities` message and posts it again, unchanged, to the frame of the first run's provider page, which it draws over the desktop, each time that frame loads: the page is no window of the desktop, so it gets no `shell:handshake`, and its page may load after the chrome sent the message.
The shell handles `minds:close-active-tab` and `minds:open-link` itself and forwards them as well; it opens an `open-link` URL inside the workspace, or, for an external link no app of the workspace takes, sends it back out with `minds:open-external` (`docs/system/blueprint/desktop-interface/contracts.md` section 5.6).
A message from `window.parent` whose type an app's `message_handlers` registers is also posted once to the shell's `POST /api/embedder-messages` with the client's id, and the shell delivers it to that app by the handler's form: posted to its route, or shown as the page it builds from the message (section 5.6 there).
The shell reads a payload only to fill a `show` handler's page and to take `open-link`'s URL.

## 12. `workspace-layout` and the op route

Subcommands: `context`, `desktops`, `list`, `load`, `open`, `show`, `focus`, `minimize`, `restore`, `maximize`, `place`, `close`, `navigate`, `refresh`, `shortcuts`, `shortcut set`, `shortcut move`, `shortcut remove`, `wallpaper`.

The op route and the command are specified by `docs/system/blueprint/desktop-interface/contracts.md` section 8, which supersedes the rest of this section: what follows is the tabbed shell's account (views, addresses, and the verbs the command refuses as retired), kept for reference.

The script posts `{op, args, requester}` to `POST /api/layout/broadcast` on the shell (loopback only): `requester` is the caller's own chat as an address (`app:chat?instance=$MINDS_CHAT_ID`, the chat id the chat app sets on every agent it creates, with `$MNGR_AGENT_ID` standing in for an agent that is its own chat), which is what `self` names and how the shell attributes the op to a client; the shell itself names no app.
The client's layout file is the truth of the arrangement, so the shell applies every arrangement op to that file itself and no browser needs to be connected for an op to land.

- **The target client.** Every op that reads or changes one client's arrangement resolves to exactly one client: `--client <id>`, else the client that most recently messaged the requester's instance (the client-activity log), else the one connected client. When none of those settles it, the op fails with `412` and a detail that lists the connected clients and their views and asks for `--client`; the shell never guesses across clients and never applies an op to every client. A `--client` with no record is `404`. `context`, `views`, `list`, and the relay verbs `rename`, `delete`, `stop`, `start`, and `replace-url` reach the whole machine and take no `--client`; `refresh <app>` and the interface reload are machine-wide too.
- **The target view.** `--view <name>` (a project's name or id, or Everything; `--layout` is an alias) names the view whose arrangement the op edits; without it the op edits the client's active view. A `--view` that differs from the client's active view also switches the client to it (the record is written and `active_view_changed` is broadcast), so the user sees what the agent arranged.
- **Document ops.** `open`, `focus`, `split`, `close`, and `move` are applied by the shell to the client's layout of the view: the file is read (materialized from the seed of the client's device kind when the client has none), edited by the pure editor (`shell/dockview_document.py`), written, and `layout_updated` is broadcast; a project view files an opened address into its tab set and a close runs the referenced-instance cleanup, exactly as a browser's save does. Placement follows the document's tree, never the screen: the anchor is the requester's own chat panel when the document holds it, else the document's active group, else its first group; a direction finds the nearest enclosing branch of the matching orientation and the sibling on that side, and tabs into that group unless `--new-group`; a split takes `--ratio` of the anchor group's own extent. A launcher (New Tab) panel is an ordinary tab and an op docks beside it, with one exception, which is per pane: a launcher alone in the group an op fills stands for that pane, and is dropped as the op's panel takes its place. A group showing nothing, or one launcher, is a pane to fill rather than split beside, so a direction naming it fills it and a `--new-group` for it is spent on it; a group holding several launchers is holding tabs the user asked for and is split beside like any other.
- **Creates.** `open <address> [--action <id>] [--param name=value]...` (and `split` of the same forms): `app:<name>` of an app with instances runs the create through the shell's relay inside the op, `--action` or the app's `default_shortcut.action` or its first declared action with every `--param`, then docks the record it made; the app's refusal (a `400`, `409`, or `503`) is the op's error, verbatim. `app:<name>?instance=<key>` docks a listed instance (`404` when nothing lists it). A bare `https://` or `http://` URL means `open app:browser --action new --param url=<url>`. A bare word that is an app name means `app:<word>`. An `open` of an address the document already shows focuses it. An op names the address it made in its answer, which `open` prints to stdout.
- **Transient verbs.** `maximize`, `restore`, `refresh`, and `reload_system_interface` change what is on screen without changing the saved document, so they alone travel as a `layout_op` message (section 8) to the resolved client's windows; `refresh app:<name>` and the interface reload go to every window.
- **Answers.** A document op answers `{"ok", "view_id", "client_id", "layout", "created_address"?}` with `layout` in the shape `inspect` prints, so the script prints its diff from the answer and exits; nothing polls.
- `rename <address> <title>`, `delete <address>`, `stop <address>`, and `start <address>` call the shell's relay routes; `replace-url <address> <path-or-url>` calls the relay's location route.
- `list` reads `GET /api/inventory` and prints, per app: `name`, `display_name`, `is_running`, `actions`, and `instances` with `key`, `address`, `title`, `status`, `docked_in` (client ids; `--view` narrows it to clients whose active view is that view). `views` reads the same document and prints every view with `tabs` (addresses) and `clients` (ids with device kind); `context` prints every client with `active_view`, `device_kind`, `is_connected`, and recent activity. `shortcuts` for Everything derives the fixed rail from the inventory's apps.
- Exit codes are `0`, `1`, `3`.
- The spellings `chat:`, `terminal:`, `service:`, `url:`, `subagent:`, and `chat-terminal:` are refused with an error that names the address to use instead.

## 13. Deep links

Honoured by the shell on page load for the requesting client, then stripped from the URL:

- `?view=<view_id>`: switch to the view.
- `&open=<address>`: dock or focus the instance in that view.
- `&action=<app>:<action_id>`: run the action.
- `&follow=<client_id>`: reserved for follow mode (deferred); stripped and ignored.

Unknown or stale targets are ignored silently.
The browser applies these itself through the paths a click takes, before it reports its first `client_state`; the `view` wins over the stored active view.
The minds chrome does not forward a deep link's query to the shell frame; that lands with the switcher (deferred, see the meta spec).

## 14. Python environments

The rules and their reasons are `docs/system/blueprint/app-environments/plan-app-environments.md`.

- **Built-in packages share one environment.** Every built-in library, service and app is named one by one in the root `pyproject.toml`'s `[tool.uv.workspace] members` (no glob under `system/`), shares the one `uv.lock`, and runs from the root venv that `uv sync --all-packages --frozen` writes. The built-in apps are also root dependencies, like the built-in services, so a `uv sync` without `--all-packages` keeps their entry points (`system/test_app_manifests.py` holds each to it, and fails on a package under `system/` that is neither listed nor standalone).
- **A built-in app's supervisord program line** execs its entry point from `.venv/bin` (`exec .venv/bin/<script>`, or `oom_tag_service.py <band> .venv/bin/<script>`), never under `uv run` and never by a bare name that a PATH could resolve to some other install. The script is one of the app package's `[project.scripts]` and need not share the program's name (the `chat` program runs `chat-app`), so a `[preview]` table, which runs the program's name when it names no command, names the script whenever the two differ. Built-in services run the same way.
- **Every user-created package is a standalone uv project.** A directory under `system/apps`, `system/services` or `system/libs` with a `pyproject.toml` that `members` does not name is a user package: its own `pyproject.toml`, `uv.lock` (seeded from the root lock when it is created) and `.venv`, no `{ workspace = true }` source, and shared code (`app-schema`, `workspace-layout`, a built-in app's package) through editable path sources, whose own workspace sources keep `imbue-common` and the mngr packages on the root's pin. User skills stay in the shared workspace. `system/test_user_packages_are_standalone.py` checks each, `uv lock --check` included.
- **A user package's program** links its venv, syncs its own project with `--locked`, then execs a script from its own `.venv/bin` (`venv_links.py ensure-project <dir> && uv sync --locked --project <dir> && ... exec <dir>/.venv/bin/<script>`), keeping wrappers such as `with_secrets.py` and the `oom_tag_service.py user` prefix. A stale lock or a failed sync fails only that program's start. A one-off of its command runs `uv run --no-sync --project <dir> <command>`, and its tests run from its directory against its own venv.
- **Every `.venv` is a link** to a target beside the uv cache (`<uv cache dir>/../venvs/<key>`), which `system/scripts/workspace_bare_scripts/venv_links.py` keeps, so uv hardlinks rather than copies.
- **The update apply** syncs the merged tree into a fresh root-venv target whenever a backend manifest (`uv.lock`, the root `pyproject.toml`, `system/config/mngr_plugins.toml`) or a built-in app's `pyproject.toml` changed, pre-flights the shell and the chat from that target's entry points, and switches `.venv` to it before the restart; only a backend manifest also reinstalls the mngr tool. A rollback switches the link back. It syncs each user package it changed in place.
- No app has a uv tool of its own. A workspace built before this layout may still carry per-app tools (`uv tool install -e system/apps/<package>`), which nothing runs; the build and a landed update remove them (`tool_env.remove_app_tool_installs`).

## 15. Memory priority

`oom_priority.bands.SERVICE_BANDS` carries `"chat": 25`, between `system_interface` (20) and `share-gateway` (35), and `"agent-observer": 24` just below it: the observer is the writer of the agent lifecycle event file every chat instance follows, so shedding it blinds every chat at once while freeing almost nothing.
The backstop listener resolves a program's band by finding the registry row whose `program` equals the program name and reading its `priority`: a `SERVICE_BANDS` key gives that band, and `user` (or an unknown name) gives `USER_SERVICE`. A program with no row falls back to `SERVICE_BANDS` by program name, then to `_NON_SERVICE_PROGRAM_BANDS` (the programs that are not apps), then to `USER_SERVICE`.
The `oom_tag_service.py <key>` prefix on a program line tags the program into its band at launch; the backstop covers what the prefix cannot.

## 16. Migration table

See [phase_09_migration.md](phase_09_migration.md); the mapping is the table in section 9 of the meta spec, made exact there. The migration writes the state files of section 7 (the projects document and the per-device seeds, never a client file), the files app's and the terminal app's stores of section 17, and the marker; it runs from bootstrap at every boot and from the update apply, and it never overwrites an output that exists.

## 17. Where app data and machine state live

Everything a program persists goes under `data/` (gitignored, restic-backed), in one of two places, chosen by what the record is about rather than by which program writes it:

- `data/.apps/<name>/`: everything an app persists about the user's things.
  Every app's instance records live here, at `data/.apps/<name>/instances.json`, whatever document shape the app uses (the library's `JsonStoreInstanceSource` for the files app; the terminal's own `{name, title, workdir}` records).
  A terminal's title and starting directory, and a file viewer's folder, are things the user chose, so they belong here even when the instance is backed by state elsewhere.
  The update-app skill treats this directory as the user's real data: verification never writes to it.
- `data/.state/` (a program's own under `data/.state/<name>/`): what a program keeps about this machine and can rebuild, or must not outlive it: the registry (`data/.state/apps.toml`), the commit a harden pass last covered each creation at (`data/.state/hardening/<kind>/<folder>.json`, written by each harden pass that merges, and once by the Caretaker's check for passes from before markers), the terminal's dispatch scripts and pty-to-tab files (`data/.state/terminal/commands/`), the shell's client layouts and client records (section 7), every isolated instance's state under `data/.state/isolated-instances/<name>/` (its pids, ports, logs, `copies/<key>/` for the directories its `--copy` flags or its manifest's preview table name, and `scratch/`), beside a preview's registry copy `<name>-preview.registry.toml`, the workspace profile snapshot at `data/.state/profile/account.json` (the workspace's account and owner and the account-keyed settings its apps consume, materialized by the client outside -- the Imbue Studio desktop or the web chrome -- and rebuilt by it from the account; read through `system/libs/workspace_profile/`, and written as the client sent it by the shell's profile route, the desktop interface's contracts section 5.7), and the update apply's own state under `data/.state/update-apply/`: its in-flight marker and emergency record, its `snapshots/`, after an apply run with `--keep-rollback-point` `last-good.json` (the kept rollback point the shell's notice reads, rewritten by a rollback with its progress and outcome, removed by a confirm) and `rollback-last.log` (what a rollback started from the notice printed), and, beside them, the records the update dispatcher and the shell's update routes (`system/libs/workspace_update_control/`, and the program an Imbue Studio app from before those routes installs) keep there (the armed schedule `schedule.json`, the skipped update target `skipped-target.json`, the update-row dismissals `dismissals.json`, the run and dispatch records `run.json`, `last-dispatch.json`, `dispatch-attempt.json`, `watchdog.json`, how the last start through the routes went `last-start.json`, that a start or an arm through them found no AI account signed in `sign-in-refusal.json`, what a workspace that arms its own updates keeps (the update settings `settings.json`, the version its release channel was last read at `channel-version.json`, the newest version a client last named `client-ceiling.json`, which values of the armed schedule are the workspace's own `schedule-origin.json`, the version of the checkout as last read `installed-version.json`, and when the template's release tags were last fetched into a checkout that named no version `release-tags-fetch.json`), the dispatcher's `dispatcher.log`, and that older app's installed `dispatcher.pyz`), where the workspace was asked to back up to and how its own setup of that stands under `data/.state/backup_setup/`, and how the initial data the workspace was handed at create stands at `data/.state/initial_data/state.json` (`system/libs/workspace_initial_data/`; the desktop interface's contracts section 5.7).

The mirror datalib keeps of the user's data from outside services is neither one app's nor machine state: it lives at `data/.mirrored-data/`, the data root the `datalib` skill, the Datalib app and every app reading the mirror share (`system/apps/datalib/README.md`). What an app adds to it stays in that app's `data/.apps/<name>/`.

The workspace's own settings layer is not rebuildable, so it lives under `data/system/profile/`: one `overrides/users/<user_id>.json` per user (a flat map of setting key to value, written by the workspace only) and the shell's `unsent.json` (account changes accepted here but not yet delivered to the account). `system/libs/workspace_profile/` resolves a setting for a request identity from these and the snapshot.

The notification outbox is not rebuildable either, so it lives under `data/system/notification_outbox/`: the sends it has not yet delivered to the inbox app (`pending/`, and the drop box `incoming/` that senders write to while the `notification_outbox` program is down) exist nowhere else, and the outbox gives up on an entry 72 hours after it was made.

A path an app takes on its command line (`--store`, `--state-dir`) defaults to these locations and is overridden only by tests.
