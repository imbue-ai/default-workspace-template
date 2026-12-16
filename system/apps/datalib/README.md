# datalib

The Datalib app: datalib's own web UI -- the Manage screen and the Add/Edit
source wizard served by `datalib-http` -- over the store the `datalib` skill
writes, so a source added through the wizard is what the agent searches and a
sync the agent runs is what the UI shows. Supervised as the `datalib` program,
defined in `datalib.conf` here, whose program line runs `launch_datalib_http.py`
under a plain `python3`.

datalib is not announced to users yet, so a workspace starts with no datalib
program at all: supervisord reads only `system/supervisord.conf.d/`, and
`datalib.conf` is not there. The `datalib` skill, used only by a user who asked
for datalib by name, runs `.agents/skills/datalib/scripts/install_datalib.sh`,
which installs the binaries, copies `datalib.conf` into
`system/supervisord.conf.d/` and loads it with `supervisorctl reread` and
`supervisorctl update`. The program autostarts, so from then on that workspace
runs it like any other app: at boot, and after a backup restore. The installed
copy is gitignored, so it is not a change in the workspace's repository.

An app is listed only once its program has registered it, so the Datalib app
appears in a workspace when the install script first starts it, and stays
listed from then on.

The app is a manifest, an icon, and that launcher; it is not a Python package,
and it is excluded from the uv workspace in the root
`pyproject.toml`. The launcher imports only the standard library and stdlib-only
packages, so it runs under the system `python3` with no venv.

The server is `datalib-http` from the datalib release pinned in
`.agents/skills/datalib/scripts/install_datalib.sh` (the same pin as the
skill; `test_datalib_pin.py` checks the two agree). That script installs the
release into `~/.local/share/datalib/<version>/` and links it into
`~/.local/bin`. The skill runs it the first time it is used, so a workspace
that never uses datalib downloads nothing; "Moving to a new release" below
says what runs it after that. The launcher does four things, in order:

1. Reads the API token (see below).
2. Registers the app and the datalib-http port 8731 through the
   `app_registration` library, which `system/scripts/forward_port.py` runs.
3. Sets its own `oom_score_adj` to the agent-subprocess band (900), which
   datalib-http and every sync step it starts inherit. Under memory pressure
   datalib is then shed before any agent or service. The program line starts
   it in the `user` band (200), the band the manifest's `priority` names; the
   OOM backstop only ever raises a process to its band, so it leaves 900 alone.
4. Replaces itself with `~/.local/bin/datalib-http --no-open
   data/.mirrored-data`, with `DATALIB_BIND=127.0.0.1:8731` and the
   token in `DATALIB_TOKEN`. From then on supervisord supervises datalib-http
   directly.

If it is started before that script has installed the binary, the launcher
exits without registering anything and supervisord retries it with its
backoff, so the app never appears with nothing behind it.

## Moving to a new release

A pin bump reaches a workspace as a change to the install script; the
installed release and the running `datalib-http` do not move with it. The
install script moves them, on a later run: it installs the pinned release
beside the old one, relinks `~/.local/bin`, restarts this program with
`verify_app.py datalib --restart --path /agent.md` (the one way an app is
restarted here; `/agent.md` is the route `datalib-http` answers without its
token), writes the release the app now runs to
`~/.local/share/datalib/serving`, and removes every other release. The
restart comes first because `datalib-http` finds its sibling binaries through
its own resolved path, so until it restarts, the app and every sync it runs
are the old release, while a newer datalib upgrades the store on its first
open and an older one cannot read it afterwards.

A switch waits while a sync is running: before anything moves, the script
asks `datalib-pipeline status` of the release in use, which lists the open
requests and the running steps from the store's own record, and a run that
finds any leaves everything as it is and says so. The skill runs the script
whenever an agent starts datalib shell work, and `env.d/2100-datalib-pin.sh`
runs it when the `serving` record does not name the pin. env-converge runs
that unit, with every other, at each boot and twice in an update-self apply:
the apply's restart of the services re-runs the one-shot `env-converge`
program, and its `env-converge upgrade` runs the units again. So a workspace
that uses datalib moves to a new pin as part of the update that brings it,
once its syncs are over, and otherwise at its next boot or the next time an
agent uses datalib. In a workspace that never used datalib the unit finds no
installed program and does nothing.

## The data root

The store's data root is `data/.mirrored-data`: the data root on the app's
command line, and the path the skill's scripts and `SKILL.md` name
(`test_datalib_pin.py` holds them to it). It is named for what it holds, the
mirror datalib keeps of the user's data, shared by the skill and the app;
data that belongs to one app stays in that app's `data/.apps/<app>/`, whether
or not datalib manages it.
There is one store; a second would need a program, port, token and window of
its own. The folder appears when the skill is first used.

## The token

`datalib-http` requires its per-process API token on every route: loopback
does not keep a web page out, and `PUT /api/config` runs shell commands. A
browser gets in by loading `/?token=<token>` once, which sets a session cookie
and redirects to `/`.

A window opens at a launch path's `path` with the launch path's `presets` as
the query string. `app.toml` declares one launch path, `ui`, at `/`. The
launcher writes a copy of `app.toml` to `data/.state/datalib-app/` with
`presets = { token = "<token>" }` appended to that launch path, and registers
the copy, so a window opens at `/?token=<token>`. `app.toml` must keep its
`[[launch_paths]]` table last for the append to land in it; the launcher
checks this and refuses to start otherwise.

The token itself is `data/.mirrored-data/system/api-token`: the launcher reads
it at start and hands it to `datalib-http` through `DATALIB_TOKEN`, so it stays
the same across restarts (a browser already holding the cookie stays signed
in) and the skill can read the same file for its bearer token. When the file
is missing or unusable the launcher mints one, and `datalib-http` writes it
there.

## Being framed

`datalib-http`'s app page refuses to be framed unless
`DATALIB_FRAME_ANCESTORS` names who may frame it, and a proxy's own
`frame-ancestors` cannot loosen that: the browser enforces both. So the
launcher sets a list that names no domain (`FRAME_ANCESTORS` in
`launch_datalib_http.py`): pages on the laptop itself (`http://localhost:*`
and `http://127.0.0.1:*`, the desktop app's window) and any `https:` page.

The proxy in front decides which of those really may. Each appends a
`frame-ancestors` of its own to every response:

- `mngr forward`, in the desktop app: the workspace's own origins and the
  Studio window's;
- the share gateway: this workspace's share domain and the share's chrome
  origin.

`datalib-http` listens on the workspace's loopback alone, so a page outside
the workspace reaches it only through one of them. A new content domain or
chrome origin changes nothing here.

The session cookie works inside the frame because `datalib-http` sets it twice:
`SameSite=Lax`, and `SameSite=None; Secure; Partitioned` for a frame on another
site (imbue-ai/datalib#1318). An older `datalib-http` ignores
`DATALIB_FRAME_ANCESTORS` and stays unframable.

## The names it answers to

`datalib-http` answers a request only when its `Host` is a loopback name or one
it knows, and any other gets a `421`. `mngr forward` sends a loopback name; the
share gateway passes on the share's own. `datalib-http` up to v0.62.0 knows
`personal-imbue.com` alone of the content domains, so the launcher lists every
tier's in `DATALIB_ALLOWED_HOSTS` (`ALLOWED_HOSTS` in
`launch_datalib_http.py`). From v0.63.0, the pinned release, it answers any name
to a request carrying the token, so a new content domain needs no entry there.
The list stays for a workspace still running an older `datalib-http`, which
moves to the pin only when the skill's install script next runs
(imbue-ai/mngr-internal#3983).

## Staying up with no window

`app.toml` sets `stop_when_no_windows = false`: a sync started from the Manage
screen runs inside `datalib-http` and has to finish after the window closes.

## Tests

`uv run --no-sync pytest system/apps/datalib` from the repo root.
`launch_datalib_http_test.py` pins the token handling and the registered
manifest copy;
`test_datalib_app.py` runs the launcher as a process, through
the real `app_registration` library and around a fake `datalib-http`
(`datalib_launcher_testing.py`); `test_datalib_pin.py` holds the skill to the
version the install script installs and to the data root the app serves, and
keeps the program out of `system/supervisord.conf.d/`;
`test_datalib_env_unit.py` runs the env.d unit against a fake workspace. The
install script's own tests, the switch to a new release included, are
`.agents/skills/datalib/python/datalib_skill/install_datalib_test.py`.
