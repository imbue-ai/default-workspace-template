# Running Python in this workspace

How to start any Python program here -- a one-off command, a script, or a
long-running service -- how code calls other workspace code, and why. The
short version:

- **Run scripts and other one-offs with `uv run --no-sync`**, unless the
  instruction you are following says `python3`.
- **Never run a long-running process under `uv run`.**
- **Code that needs other workspace code imports it.** The two rules above are
  for commands you run. Code does not start one of the workspace's own
  scripts, modules or commands as a process, except for the reasons in
  "Calling workspace code from Python", each kept with a marker.

## Contents

- One-offs: `uv run --no-sync`
- When the instruction says `python3`
- The two tiers, and how scripts are laid out
- Calling workspace code from Python
- When a launch or an import-path edit has to stay
- Long-running processes: sync, then `exec` the entry point
- User packages are standalone projects
- Keep startup imports light

## One-offs: `uv run --no-sync`

A one-off is anything you start and wait for: a CLI (`mngr`, `app-manifest`,
`tk`, `pytest`, `ruff`), a skill's script, `python -c ...`. Run it from the
repo root as `uv run --no-sync <command>`.

A plain `uv run` first checks `uv.lock` against every `pyproject.toml` and
syncs the venv to it. That costs time on every call (roughly 100-140 ms on
top of `--no-sync`, measured under gVisor), and when the lock has drifted it
rewrites `uv.lock` in the middle of whatever you were doing. `--no-sync` skips
both and leaves about 40 ms of uv over running the entry point directly.

The venv stays current without those per-call syncs:

- the workspace syncs `--frozen` from the committed lock at boot, and a
  worker's checkout at provisioning;
- a claude or codex session starts with the same sync
  (`system/scripts/session_start_sync.sh`), which never rewrites `uv.lock`: if
  the lock has drifted from `pyproject.toml` it says so once and syncs from
  the lock as committed. Other harnesses have no session-start hook, so on
  them run `uv sync --all-packages --frozen` yourself when a `pyproject.toml`
  or `uv.lock` changed since the workspace booted;
- after a merge or pull that changes a `pyproject.toml` or `uv.lock` (a
  worker's branch that added a skill or a dependency, say), run
  `uv sync --all-packages --frozen` before the next one-off;
- after you change a dependency yourself, run `uv lock` and then
  `uv sync --all-packages`, and commit the new `uv.lock` with the change.

`.venv` is a symlink to a directory beside the uv cache, so uv hardlinks
packages instead of copying them. Leave it to the workspace: never replace it
with a real directory, delete its target, or point it somewhere else. If a sync
fails with "failed to create directory `.venv`: File exists", the link's target
is gone; `python3 system/scripts/workspace_bare_scripts/venv_links.py ensure .`
recreates it, and the sync then refills it.

`--no-sync` is a no-op for a script carrying inline (PEP 723) metadata: uv
always runs those in their own environment.

## When the instruction says `python3`

Some scripts run with the system `python3` and no venv at all -- hook
scripts, the bug-report collector, steps that run before the venv exists, and
scripts that other programs call by path. Where a doc, a config file or a
skill tells you to run something with `python3`, do exactly that. Everywhere
else, use `uv run --no-sync`: a stdlib-only script runs fine under it, while
`python3` on a script that needs the venv fails at its first third-party
import.

## The two tiers, and how scripts are laid out

Every Python script here is a module of a package, with one exception below. A
skill keeps its code in its own uv project, `python/` (`python/pyproject.toml`,
package `python/<skill_name>_skill/`), and any shell scripts in `scripts/`.
`.agents/shared/scripts` (package `agents_shared`) and `system/scripts` are a
project each. A script's module has its own `if __name__ == "__main__":` block
and runs by its path
(`uv run --no-sync system/scripts/workspace_scripts/verify_app.py`). Such a
run puts the module's own directory first on `sys.path`, so a package with one
never holds a module named like a standard-library module.

An entry file (a stub at the top of a `scripts/` dir) is kept only where
something outside this release runs a fixed path, where a script that runs
with no venv imports other modules of its package, or where a script must put
a directory on `sys.path`; each stub says which. A stub run by the system
`python3` finds its package only because Python puts the stub's own directory
first on `sys.path`, so it is run as `python3 <path>`, never with `-I`, `-P`
or `PYTHONSAFEPATH` set.

The code runs under one of two interpreters, and what it imports decides which:

- **Bare tier**: code whose imports are all standard library -- the bare
  packages (`workspace_bare_scripts`, update-self's) and the stdlib-only
  libraries on the bare search paths (`BARE_SEARCH_PATHS` in
  `system/entry_points_testing.py`) count as standard library here -- runs
  under the system `python3` with no venv. It gains nothing from the venv and
  would pay for it on every start: from the venv, `notify_user.py` took 120 ms
  against 61 ms under `python3`. That matters most for what runs often, such
  as the agent hooks on every tool call. Some code must run with no venv
  whatever it imports, so it stays in this tier. The cases are below, each
  with one example; the code itself says which case it is in (in its
  docstring, or in the `no-venv` marker on its import-path edit), and that,
  not this list, is where to look:
  - no venv exists yet where it runs, such as the build steps before
    `uv sync`;
  - the venv may be broken or mid-change, such as update-self;
  - the venv installs another copy of it, such as update-self's staged copy of
    the target release;
  - something outside this release runs it as `python3 <path>`, such as
    Imbue Studio running `background_tasks.py`.
- **Venv tier**: code that imports a third-party package, or a venv-tier
  package of this workspace, runs from the root venv through
  `uv run --no-sync <entry>`. It may use any dependency its `pyproject.toml`
  declares.

Code that must run with no venv has everything it imports made bare too.
Other stdlib-only code is bare only because that is lighter to run. It may import
what bare code already can (the standard library, the bare packages and the
libraries on the bare search paths), but it never widens that set: once it needs
anything else, it moves to the venv tier and its callers switch to
`uv run --no-sync`. It does not get a new bare search path, and it
does not hold another package's module to the standard library.

A bare module that imports a bare package it does not sit beside puts that
package's directory on `sys.path` itself, only when it runs by its path
(`if not __package__:`), as path arithmetic on `Path(__file__)`. A test holds
every such edit to the directories the bare type check searches, so what
the checker resolves is what the runtime imports.

A skill whose Python is one standard-library-only script is the exception to
the package layout: a **bare skill** keeps it as `scripts/<skill_name>.py`
(underscores for hyphens), optionally with its test beside it as
`scripts/<skill_name>_test.py`, and no `python/` project. It runs as
`python3 .agents/skills/<name>/scripts/<skill_name>.py`, and is type-checked
like the rest. A skill that needs a dependency, or a second module, uses the
`python/` project instead.

You never need to know which tier a script is in: follow the rule at the top
(`uv run --no-sync`, unless the instruction says `python3`).

## Calling workspace code from Python

Code that needs another part of the workspace imports it, declaring its
package in its own `pyproject.toml`. It does not start one of the workspace's
own scripts, modules or commands as a process (`python3 <path>.py`,
`sys.executable` and a path, `-m <module>`, `uv run --no-sync <command>`) to
get what an import gives: each run costs an interpreter start, and its
arguments and results become command-line words and printed text that no type
check reads.

Start a process only when the call needs one of its own:

- the code is the other tier's: bare code calling venv-tier code, or a step
  that must still run when an update may have broken the venv;
- the work must outlive its caller (a detached run, a rollback that restarts
  the caller), or be cut off at a deadline without taking the caller with it;
- the code to run is another tree's: the target release's staged copy, or the
  checkout's current one where an import would load the copy the caller
  started with;
- the process is the point: a wrapper that execs the command it is given, or
  a server;
- the code only prints the command, for an agent to run in a shell (a test
  selection's lines): it starts nothing itself.

A deadline is a reason only for work that can hang where no timeout reaches.
Work made of network or subprocess calls that each carry a timeout of their own
takes the deadline as an argument and checks it between calls.

A test fails on any place that names one of the workspace's own programs to
run, and another on any edit to the import path (`sys.path`, `PYTHONPATH` in
Python or a shell script, a pytest `pythonpath` setting), unless a marker
below keeps it. Both are in `system/test_python_launch_rules.py`.

## When a launch or an import-path edit has to stay

A site that one of the reasons above really applies to keeps its process with
a marker among the comment lines directly above its statement, naming the
reason:

```python
# own-process: wrapper -- hands the pairing link to node without Python reading it
command = ["python3", WITH_SECRETS, SECRETS_FILE, "--", "node", str(SCRIPT)]
```

| Reason | The bullet above it stands for |
|---|---|
| `other-tier` | the code is the other tier's |
| `outlives-caller` | the work must outlive its caller |
| `deadline` | the work must be cut off at a deadline, and can hang where no timeout reaches |
| `other-tree` | the code to run is another tree's |
| `wrapper` | a wrapper that execs the command it is given |
| `server` | a server |
| `printed` | the command is only printed, for an agent to run |

An import-path edit that has to stay takes `# import-path: <reason> -- <why>`
the same way, with `no-venv` (the code runs with no venv to install what it
imports: the bare tier, or `uv run --no-project`) or `other-tree` (it loads
code from a tree known only at run time).

The why answers what a reviewer of this one site asks: why it cannot be an
import, or why this code runs with no venv. For a process, or an
`other-tree` edit, the why says what an import would break or could not do
(`the boot re-syncs the venv after this process started, so an import
would load the venv as it was at start`). For bare code, no venv is the tier
rule, so the why names the stdlib-only packages it imports beyond the
standard library (`its only import beyond the standard library is the
stdlib-only oom_priority`); who runs it as `python3 <path>` follows from its
tier and is no reason. Code that must run with no venv whatever it imports
names what runs it and why no venv is usable there (`update-self and Imbue
Studio's update dispatcher run it, in place and from the staged copy, and an
update must run when the venv is what it broke`). A why that only restates
the reason -- `the system python3 runs this with no venv` -- says nothing
`no-venv` does not.

A marked site passes, and a marked `sys.path` edit may add a directory
outside the bare search paths, except in code the system `python3` runs, where
only an `other-tree` edit may. A marker with another reason, with no why, or
with no site of its kind below it fails the test. Each marker is a claim
someone will check, so an agent that adds one names it in its report; and a
marker is never the way past the test when the site can become an import --
restructuring the caller and the code it reaches for is the expected fix, even
when they are not the code the agent came to change.

## Long-running processes: sync, then `exec` the entry point

A supervisord program (or anything else that stays up) runs its entry point
directly from a venv, never under `uv run`. A built-in one runs from the root
venv:

```ini
command=python3 system/services/oom_priority/bin/oom_tag_service.py host-backup bash -c "uv sync --all-packages --frozen && exec .venv/bin/host-backup"
```

Under `uv run`, a `uv` process would stay resident as the program's parent
for its whole life (about 19 MB each), sit between supervisord and the
program, and could relock the workspace on every restart. The `--frozen`
sync makes sure the entry point exists and matches the committed lock without
ever rewriting it.

## User packages are standalone projects

Every Python package the user's agents create under `system/apps`,
`system/services` or `system/libs` is its own uv project: its own
`pyproject.toml`, `uv.lock` and `.venv`, and not a member of the root
workspace (the root `pyproject.toml`'s `members` names only the built-in
packages). So a dependency one of them adds never moves the versions the chat,
the shell or another user package run on, and two user packages can pin
different versions of the same library. User skills stay in the shared
workspace. The rules:

- **Change its dependencies in its own directory:** `uv add <package>` (or
  `uv lock` after a hand edit, then `uv sync`) in `system/<kind>/<package>/`.
  Never `uv sync --all-packages` for it, and never add it to the root
  `members`.
- **Depend on shared code by editable path** (`app-schema`,
  `workspace-layout`, `ai-integration`, a built-in app's package):
  `[tool.uv.sources] app-schema = { path = "../../libs/app_schema", editable = true }`.
  The path is relative to the package: `uv add --editable` records an absolute
  path as given, and one into a worker's worktree stops resolving when the
  worktree is removed, so a private instance refuses to boot from it.
  The library's own workspace sources then apply in the package's lock, so
  `imbue-common` and the mngr packages come from the root's mngr pin; never
  write a source for `imbue-common` yourself (a second source for one package
  fails to lock).
- **Its program syncs and execs its own venv at start:** link its venv, sync
  its own project with `--locked`, then exec a script from its own `.venv/bin`:

  ```ini
  command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/services/<package> && uv sync --locked --project system/services/<package> && exec system/services/<package>/.venv/bin/<name>"
  ```

  A stale lock or a failed sync fails that program's start and nothing else.
- **A one-off of its command** runs from its project:
  `uv run --no-sync --project system/<kind>/<package> <command>`. Its tests run
  the same way from its directory (`uv run --no-sync pytest`), against its own
  venv, which holds its `dev` group.
- **In a worker's checkout its venv starts empty.** The worktree's setup links
  every user package's venv but syncs none: a worker touches one package, or
  none. There `uv run --no-sync` in the package fails with `Failed to spawn`
  until the package is synced, once: `uv sync --locked` in its directory
  (`uv sync --locked --project system/<kind>/<package>` from the repo root),
  which fills the venv from the package's own lock and fails instead of
  rewriting a lock that has drifted. The test gate prints that sync ahead of a
  user package's lines, and an isolated or preview boot syncs the package it
  boots.
- `system/test_user_packages_are_standalone.py` checks every user package
  against these rules and its lock with `uv lock --check`.

## Keep startup imports light

A one-off pays for its imports on every call, and on gVisor that dominates:
importing pydantic and building models took about 450-560 ms of a CLI's
startup, against the 40 ms that uv adds. So in a script or CLI entry point,
import only what every invocation needs at the top of the module, and import
heavy libraries (pydantic, loguru, click, httpx, ...) inside the function or
subcommand that uses them. A test holds every entry point to this, with no
exceptions. When code whose signatures name a heavy library's types serves only
some subcommands, give it a module of its own and import that module inside
those subcommands.
