# Service process mechanics (supervisord)

Shared reference for the supervisord layer beneath a service -- its
`[program:<name>]` definition, and how to add, remove, modify, or inspect a
program. Reach for this from any service flow (`update-app`,
`build-app`) when a change touches *how a service runs* (its port,
command, logs) or adds/removes a program, rather than only its code.

Background services are defined as `[program:<name>]` sections, one program
per file under `system/supervisord.conf.d/`, pulled in by an `[include]` glob
in `system/supervisord.conf` at the repo root (which otherwise holds only the
daemon's own config). The `bootstrap` tmux window syncs the venv and runs
`bootstrap`, which does first-boot setup and then `exec`s `supervisord` in the
foreground; supervisord starts and supervises every program. supervisord
does **not** watch the config file -- you apply changes with
`supervisorctl`.

## Contents

- A program generated for an app
- Program format
- OOM priority (memory-pressure shedding)
- Adding a service
- Removing a service
- Modifying a service
- Inspecting services
- Important

## A program generated for an app

The program files of an app the workspace built or installed (one with a
record under `system/config/apps/`) are generated from its `app.toml` and its
record by `app-install`, and each begins with a comment saying so. The
sections below on adding, removing and modifying a program are for every
other program; for such an app:

- **Add it** with the `build-app` skill's scaffolder, or
  `uv run --no-sync app-install add <package>` for an app directory that
  already exists.
- **Change how it runs** in its `app.toml` (`[run]`, `[[services]]`,
  `[[secrets]]`; a `command` there is one of the app's console scripts when
  the app has a `pyproject.toml`, and is run as given otherwise), then
  `uv run --no-sync app-install regenerate <name>` and
  `supervisorctl reread && supervisorctl update`. Never edit the generated
  file: `uv run --no-sync app-install check` reports it, and the next
  regenerate overwrites it.
- **Remove it** with `uv run --no-sync app-install uninstall <name>`.

## Program format

```ini
[program:<name>]
command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/services/<package> && uv sync --locked --project system/services/<package> && exec system/services/<package>/.venv/bin/<name>"
directory=/home/user/workspace
autostart=true
autorestart=true
# A built-in service retries forever. A user app bounds its crash loop instead;
# see the startsecs/startretries field below.
startretries=1000000
stopasgroup=true
killasgroup=true
stdout_logfile=/var/log/supervisor/<name>-stdout.log
stderr_logfile=/var/log/supervisor/<name>-stderr.log
stdout_logfile_maxbytes=10MB
stderr_logfile_maxbytes=10MB
stdout_logfile_backups=3
stderr_logfile_backups=3
```

Key fields:

- `command` -- the program to run. Never run a long-running program under
  `uv run`: sync `--frozen`, then `exec` the entry point, so no `uv` process
  stays resident as its parent (see
  [running-python.md](running-python.md)). **supervisord exec's this directly (no
  shell)**, so anything that chains with `&&`, sets an inline env var, or uses
  other shell syntax must be wrapped in `bash -c "..."`:

  ```ini
  command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/apps/<package> && uv sync --locked --project system/apps/<package> && python3 system/scripts/forward_port.py --manifest system/apps/<package>/app.toml --url http://localhost:8090 && exec system/apps/<package>/.venv/bin/<name>"
  ```

  The `python3 system/services/oom_priority/bin/oom_tag_service.py user` prefix is the **OOM band tag**
  (see below) -- keep it as the outermost command, in front of any `bash -c`
  wrapper. `forward_port.py --manifest` reads the app's `app.toml` (its
  registered name, display name, icon, and the supervisord `program` that
  runs it, which is what lets the shell Quit the app, stop it once no window
  shows it, hold its port while it is stopped, and start it again on the next
  request) and registers the app at `--url`. The manifest's `name` becomes the leading
  label of the app's origin hostname (`http://<name>.<workspace-host>/`), so
  it must be DNS-safe: lowercase letters/digits with single hyphens
  (underscores are tolerated only for legacy names like `system_interface`),
  not `localhost`, and not starting with `host-` or `agent-`. The app then
  execs its entry point from a venv, never through `uv run`: a built-in from the
  root venv (`.venv/bin/<name>`), and a user-built app or service from its own,
  after syncing it (`system/apps/<package>/.venv/bin/<name>`; see "User packages are
  standalone projects" in [running-python.md](running-python.md)). A registration with no app directory (a preview, an isolated test
  server, the owner-exec service) keeps the manifest-less
  `forward_port.py --name <name> --url <url>` form with `--internal` or
  `--no-icon`, and never passes `--program`.
- `directory=/home/user/workspace` -- run from the repo root, so cwd-relative paths
  (`data/...`, `system/scripts/...`) resolve. Set this on every program.
- `autostart=true` -- start when supervisord boots.
- `autorestart=true` -- restart a long-lived daemon whenever it exits. (This is
  the replacement for the old `restart = "on-failure"`; the standard daemons all
  use `true`.) For a **one-shot** task that should run once and then stay
  stopped, use `autorestart=false` plus `startsecs=0` and `exitcodes=0` (see the
  `deferred-install` program for an example).
- `startsecs` / `startretries` -- how a crash loop ends. A program that dies
  before it has been up `startsecs` counts as a *failed start*, so supervisord
  backs off and gives up in FATAL after `startretries` attempts. A **user app**
  carries `startsecs=30` and `startretries=5` (what the `build-app` scaffolder
  writes), so a broken app stops rather than restarting several times a second
  for the life of the workspace -- each restart also re-registers the app. The
  **built-in services** keep `startretries=1000000`, deliberately: the workspace
  is unusable without them, so retrying forever beats giving up. Note that a
  program with `startsecs=30` sits in `STARTING` for its first 30 seconds, and
  `supervisorctl start`/`restart` block for that long although the app answers
  within a second; bounce an app with `uv run --no-sync system/scripts/workspace_scripts/verify_app.py
  <name> --restart ...` instead, which starts it through supervisord's RPC
  without waiting and reads readiness from the port. Only `BACKOFF` or `FATAL`
  means it failed.
- `stopasgroup=true` / `killasgroup=true` -- signal the whole `bash -c` process
  group on stop, so a wrapped command shuts down cleanly.
- `stdout_logfile` / `stderr_logfile` (+ `*_maxbytes` / `*_backups`) --
  separate, rotated, container-local logs under `/var/log/supervisor/`. These
  are **not** under `data/`, so they are not backed up. If you omit them,
  supervisord writes AUTO logs into its `childlogdir` (`/var/log/supervisor`)
  instead.

A service that needs a credential the user supplied through the
`connect-external-service` skill's secret card runs its entry point under
`python3 system/scripts/with_secrets.py data/.secrets/<name>.env -- <command>`
inside the `bash -c` string, so the file's variables reach that process and
nothing else does; the value goes in no config file and no command line, and
the secrets guard refuses the direct reads of the file it recognises.

Services inherit the agent environment (`MNGR_AGENT_STATE_DIR`,
`MNGR_HOST_DIR`, `LATCHKEY_*`, ...) from the bootstrap shell
that launched supervisord -- you do not need a per-program `environment=`.
(`CLAUDE_CONFIG_DIR` is deliberately NOT in that environment: a claude is bound
to a provider account on its `mngr create`, and a create that names no account
gets the workspace's default one from `.mngr/settings.local.toml`, which the
chat app maintains; `~/.claude` holds no credential.)

One built-in program has no app directory and no manifest: `agent-observer`
runs `mngr observe --quiet` from the primary agent's work dir and writes the
agent lifecycle event file under `MNGR_HOST_DIR` that every chat instance
follows. There is exactly one per workspace (it holds mngr's single-writer
lock); a chat never starts its own, and `supervisorctl restart agent-observer`
is how to bounce it.

## OOM priority (memory-pressure shedding)

A background `earlyoom` daemon sheds processes when the container runs low on
memory, most-expendable first (see `system/services/oom_priority/README.md`). Prefix every
service `command` with `python3 system/services/oom_priority/bin/oom_tag_service.py user` so a
**user-created** service is shed *before* any built-in service (the UI, tunnel,
terminal, backups) under memory pressure -- those are the workspace's lifelines
and should outlive a service you added. The wrapper sets the process's
`oom_score_adj` and then `exec`s your real command, so it adds no runtime
overhead.

Only the built-in template services pass their own name instead of `user` (e.g.
`... oom_tag_service.py system_interface ...`); anything you add should use
`user`. There is no protected escape hatch: an unknown key defaults to the
`user` band, and if you omit the prefix entirely a backstop listener
(`oom-tag-backstop`) tags the service into the `user` band shortly after it
starts anyway. Still include the prefix -- it applies the band at spawn rather
than ~1s later, and it keeps the command self-documenting.

## Adding a service

1. Write a new `[program:<name>]` section to its own `system/supervisord.conf.d/<name>.conf`.
2. Apply it:

   ```bash
   supervisorctl reread && supervisorctl update
   ```

   `reread` re-parses the config; `update` starts newly-added programs, stops
   removed ones, and restarts changed ones.
3. Confirm it is running: `supervisorctl status <name>`. Then scan its log with
   the `check-app-errors` skill: a program that is up may still be logging errors.

## Removing a service

1. Delete the program's `system/supervisord.conf.d/<name>.conf`.
2. `supervisorctl reread && supervisorctl update` -- supervisord stops and
   forgets the removed program.

For an app without a record, also drop its `data/.state/apps.toml` entry with
`python3 system/scripts/forward_port.py --name <name> --remove`. An app with a
record is removed with `uv run --no-sync app-install uninstall <name>`
instead; the `update-app` skill covers the full teardown.

## Modifying a service

1. Change the program's `command` (or other fields) in its `system/supervisord.conf.d/<name>.conf`.
2. `supervisorctl reread && supervisorctl update` applies the change (it
   restarts the program when its definition changed). To bounce a program
   without editing its config, use `uv run --no-sync system/scripts/workspace_scripts/verify_app.py
   <name> --restart` for an app (no 30 s wait) or `supervisorctl restart <name>`
   for a daemon.
3. Once it is back up, scan its log with the `check-app-errors` skill.

## Inspecting services

```bash
supervisorctl status                 # all programs + states
supervisorctl status <name>          # one program
supervisorctl tail -f <name> stderr  # follow a program's stderr log
```

Or read the log files directly under `/var/log/supervisor/`.

## Important

- Program names must be valid supervisord program names (no spaces). A name
  registered via `forward_port.py` must additionally be DNS-safe (lowercase
  letters/digits with single hyphens, underscores only for legacy names,
  not `localhost`, not starting with `host-` or `agent-`) because it becomes
  the leading label of the service's origin hostname.
- supervisord only manages the programs declared under
  `system/supervisord.conf.d/`; it does not touch the main agent window or
  other tmux windows.
- If you need a one-off command, just run it directly rather than adding a
  program.
- For standing up a new app (Flask lib or wrapping a third-party
  server), use the `build-app` skill -- it generates the `[program:*]`
  block and `forward_port.py` wiring for you.
