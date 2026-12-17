# Workspace internals

This workspace is created from default-workspace-template: a self-contained
template for running a persistent Claude agent that delegates work to
sub-agents and can manage its own apps and background services.

## Usage

```bash
mngr create my-workspace main -t local \
    --host-env MINDS_WORKSPACE_NAME=my-workspace \
    --project ~/project/default-workspace-template
```

## Creations

Users make "creations". There are conventions for the common kinds:

- an **app**: something the user opens as a tab and interacts with. Lives
  under `system/apps/<package>/` beside its `app.toml` manifest (name, display
  name, icon, instances, priority, criticality, program), runs as a supervisord
  program from a venv (the workspace venv for a built-in app, its own for one
  the user's agents build, a standalone uv project), registers its manifest and port
  via `forward_port.py --manifest`, and is served at its own browser origin: the
  app's name is prefixed as a hostname label on the workspace host, so
  locally the app lives at `http://<name>.<host-id>.localhost:8421/` (the
  workspace host id looks like `host-<32hex>`; shared hostnames follow the
  same prefix rule on a longer base). Nothing proxies or rewrites app
  traffic, so registered app names must be DNS-safe hostname labels
  (lowercase letters/digits with single hyphens, not `localhost`, not
  starting with `host-` or `agent-`).
- a **skill**: teaches the agent how to do work the user cares about (including
  scripts and CLI tools, which ship inside the skill that knows how to use
  them). A skill that is automatically run on a schedule is called an
  "automation": a routine with a `skill`, run by `system/libs/routines/`;
  the nightly Caretaker (`system/routines/caretaker.toml`, its check in
  `system/services/caretaker/`) is the built-in example. Lives under
  `.agents/skills/<name>/`.
- a **routine**: something that runs on a schedule and then exits, a command
  or a skill. One TOML file under `system/routines/<id>.toml` (the root
  `routines` symlink), made and changed with the `routines` command (the
  manage-routines skill) and shown by the Routines app
  (`system/apps/routines/`); see `docs/system/specs/routines/spec.md`.
- **data**: documents, images, notes, or data created by apps and skills.
  Lives under `data/`.
- **customizations**: changes to any of the above -- everything in the
  workspace can be modified.

A **service** is a background program with no tab, supervised by supervisord;
work that runs on a schedule and then exits is a routine, not a service (the
Caretaker's check is one). Standalone services live in `system/services/`; a
service that exists solely to support one app lives in that app's folder and
is named `<app>-<role>`.

## Structure

- `AGENTS.md` - Agent instructions (`CLAUDE.md` loads it and adds Claude-only notes)
- `apps` / `skills` / `routines` - Top-level symlinks to `system/apps/`,
  `.agents/skills/` and `system/routines/` for discoverability
- `system/config/parent.toml` - Upstream repo for pulling updates
- `system/config/doorway.toml` - The version of the machine's doorway a
  release was released with, which a workspace's update asks its machine for
  before it changes anything in the workspace
- `.mngr/settings.toml` - Agent types, create templates, command defaults
- `.agents/skills/` - Agent skills (task delegation, app building, self-update)
- `system/scripts/` - Utility and provisioning scripts
- `system/supervisord.conf` + `system/supervisord.conf.d/` - Supervisord
  config (one file per program under `conf.d/`) defining the apps' and
  services' programs
- `system/apps/` - Everything tab-openable: `system_interface/` (the workspace
  web UI -- the special app that hosts the other tabs), `chat/` (the agent
  chats), `terminal/`, `files/`, `screen/` (the streamed Linux desktop, with the
  browser as its launch path), `routines/` (Routines), `memory/` (Memory, the agents'
  memories), `system_monitor/` (System Monitor),
  and every user-built app, each with an `app.toml` manifest; every built-in
  app is a member of the root uv workspace, named in its `members`, and runs
  from the root venv; every user-built app, service or library under `system/`
  is a standalone uv project with its own `uv.lock` and `.venv`)
- `system/services/` - Standalone background services (`caretaker/`,
  `share_gateway/`, `host_backup/`, `env_converge/`, `oom_priority/`)
- `system/libs/` - Support libraries, including `bootstrap/` (first-boot
  setup, then launches supervisord to supervise the apps and services),
  `app_manifest/` (the manifest and registry models), and `routines/`
  (everything that runs on a schedule: the runner, the scheduler and the
  `routines` command; the definitions themselves are under `system/routines/`)
- `data/` - Gitignored workspace data: documents and project folders, uploads,
  memories, tickets, secrets, machine state, and per-app data (see
  `data/README.md`)
- `system/vendor/mngr-assets/` - The few non-Python files this workspace needs
  from mngr (the embed contract and service icons the UI bundles, the style
  guide), fetched at build time from the mngr commit `pyproject.toml` pins.
  mngr itself is installed as packages from that same commit, not vendored.
  On `main` the pin always names the public mngr mirror. A branch iterating on
  a paired mngr change may pin the private mngr-internal repo instead; such a
  build needs a credential, delivered by whoever runs the build to
  `/run/secrets/mngr_internal_git_token` (a BuildKit secret on docker, an
  uploaded file on lima/modal) and used by `system/scripts/_mngr_git_auth.sh`
  around just the commands that fetch mngr. The BuildKit lines that deliver it
  (`--secret` on the docker create templates, `--mount=type=secret` on two
  Dockerfile RUNs) exist only with a private pin, since they need `docker buildx`
  and a public pin must build without it; `system/scripts/set_mngr_pin.py` moves
  the pin and those lines together and is their only writer. Before such a branch
  merges, the mngr side exports the branch's public subset to the mirror and the
  pin moves to that public commit (`just dwt-mngr-pin-export` in the mngr repo):
  CI's `pin-is-public` job, which `main` requires, refuses a private pin, and a
  `minds-v*` tag never carries one (`release-pin-gate.yml`). One mngr directory is
  committed here rather than fetched at build time: `.agents/skills/imbue-studio/`
  is a verbatim copy of the published Imbue Studio skill at the pinned commit, its
  `SKILL.md` and every file beside it, so every harness that reads the skills tree
  has it. The mngr side's pin move copies it with the pin through
  `system/scripts/vendor_mngr_skill.py --write`, the copy's one writer, and the same
  CI job checks the copy against the pinned commit with its `--check`; edit it in
  the mngr repo, never here.
- `.venv` - The root venv, as a symlink: every `.venv` (the checkout's, each
  worktree's) links to a target under `<uv cache dir>/../venvs/`, beside the uv
  cache on the root filesystem (`/var/cache/user/venvs` on docker), so uv
  hardlinks its files from the cache instead of copying them onto the volume.
  `system/scripts/workspace_bare_scripts/venv_links.py` owns the links: the boot
  window, worker provisioning, the session-start sync and the build run its
  `ensure` before their syncs, which creates a missing target (a rebuilt root
  filesystem drops them; the next sync refills it from the cache), turns a real
  `.venv` directory into a link, and deletes every target whose link is gone
  (each records its link in a sibling `.owner.json`). The update apply syncs a
  manifest change into a fresh target, pre-flights from it, and switches the
  link just before its restart; a rollback switches it back. A target on a
  different filesystem from the cache gets a warning in the boot log. Every
  user package's own `.venv` is a link the same way: the boot window and worker
  setup link each without syncing it, its program syncs it at start, the build
  syncs each (`system/scripts/workspace_bare_scripts/user_packages.py`), and in
  a worker's checkout the test gate's sync line for it or an isolated or
  preview boot of it fills it.
- `system/vendor/tk/` - A vendored copy of the
  [tk](https://github.com/wedow/ticket) ticket tracker. The `ticket` script
  (also callable as `tk`) manages tickets stored as markdown. We point
  `TICKETS_DIR` at `data/.tickets/` (set in `.mngr/settings.toml`'s
  `host_env`) so tickets live alongside the rest of the workspace's data
  (covered by the restic host backup).

## Continuous integration

`.github/workflows/ci.yml` runs on every PR and push to `main`. The `test`
job checks the lockfile, the mngr pin and the frontends on a bare runner. The
Python suites run in the `test-offload` job, inside the workspace
image on Modal through [offload](https://github.com/imbue-ai/offload): one
config per pytest root at the repo root (`offload-modal.toml`,
`offload-modal-chat.toml`, `offload-modal-system-interface.toml`). The auth
sandbox library (`system/libs/auth_sandbox`), its own uv project outside the
root workspace, is the exception: its suite always runs in the `test` job,
from its own venv, against the latchkey CLI `setup_system.sh` pins. The
checkpoint image is `system/Dockerfile` as shipped, plus a first boot
(`default-workspace-template-seed`) and `system/scripts/offload_sandbox_init.sh`
(the Screen's env.d unit, Fortress included, and the offload binary); it rebuilds only when one of
the config's build inputs changes, and every other commit rides it as a thin
source diff followed by `system/scripts/offload_post_patch.sh`. Inside the
image any test that skips fails the job
(`system/libs/pytest_workspace_env`). Coverage for the two app suites is
measured there and held to each app's floor on the runner.

That job needs two things this repo cannot provide for itself, and skips
without them: the repository variable `TEST_IN_WORKSPACE_IMAGE=true`
(unset in a workspace repo made from the template, which then runs the
Python suites on the bare runner in the `test` job, as fork PRs do), and the
Modal token, read from Vault through the `dwt_ci_gh` role defined in
`imbue-ai/vault` (`terraform/github_actions.tf`), which is bound to this
repository and can read only `mngr/ci/MODAL_TOKEN_ID` and
`mngr/ci/MODAL_TOKEN_SECRET`. offload records its image cache in git notes
(`refs/notes/offload-images`), which is why the job has `contents: write`.

## Create templates

- `worker` - For sub-agents created via the launch-task skill and the flows built on it (the crystallize / update / heal creation lifecycle, including the careful flow for a critical app). Includes code review. Nothing is installed into the worker's own `.agents/skills/`: a worker running a harden pass invokes the `harden-worker` skill, a tracked skill at `.agents/skills/harden-worker/` that the checkout in its worktree already carries.

## Creation harden lifecycle

The main agent can promote ad-hoc work into reusable creations, fix creations that fail, and extend creations that came up short -- across skills, apps, services, and the system interface. The user-invokable surface is three generic operation leads (main agent side), each parameterized by the creations a pass covers and their types. A pass hardens one change: every creation the change touched, with one worker.

- `crystallize-creation` - Create a new creation (default: a skill reconstructed from the just-finished turn). Invoked directly post-turn, or by the live-half wrappers: `build-app` once the user confirms the working app, `fetch-process-show` once the first sketch over the fetched data is on the user's screen.
- `heal-creation` - Fix a skill, app, or service that errored or produced wrong results.
- `update-creation` - Extend / refactor / verify a skill, app, service, or shared reference; one flow with a committed-vs-emergent design-gate toggle.

Each lead spawns a `worker` sub-agent whose task file has it invoke the `harden-worker` skill (`.agents/skills/harden-worker/SKILL.md`), the single generic worker contract. The worker reads the operation and the creations (each with its type) from its task file and composes the universal `harden-creation.md` contract with one `op-*.md` and a `type-*.md` reference per type among them, under `.agents/skills/harden-worker/references/`. Workers commit to `mngr/<task-name>` branches; main merges a finished pass without asking the user to approve it, and tells them in one line what changed. (The same template also backs `update-app`'s careful flow for a critical app, which wraps `update-creation` for the whole change the critical app is part of, creates the worker at approval on the branch the lead built up, and adds its preview and its go-live through the atomic update apply.)

Crystallized skills are marked with `metadata.crystallized: true` in their SKILL.md frontmatter and follow the [agentskills.io](https://agentskills.io/specification) layout (`scripts/run.py` as the entry point, with the code behind it in the skill's own `python/` uv project -- see "Packaging" in `.agents/shared/references/spec-summary.md` -- companion SKILL.md, optional `references/` and `assets/`).
