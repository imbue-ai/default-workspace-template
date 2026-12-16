# system/scripts/

Provisioning and utility scripts. Their Python lives in one of two packages
here (one uv project, `pyproject.toml`): `workspace_bare_scripts/`, which the
system `python3` runs with no venv and which imports only the standard library
(and the stdlib-only libraries its hook stubs put on `sys.path`), and
`workspace_scripts/`, whose modules run from the root venv (`uv run --no-sync`).
A module runs by its own path; an entry stub at `system/scripts/<name>.py` is
kept only where something outside this release runs that path or the script
needs a directory put on `sys.path`, and each stub says which. See
`.agents/shared/references/running-python.md`.

- Image build / provisioning: `setup_system.sh`, `install_dependencies.sh`,
  `build_workspace.sh`, `write_apt_sources.sh`, `seed_home_skeleton.sh`,
  `default_workspace_template_seed.sh`, `install_secret_scanners.sh`,
  `_provision_guard.sh`, `_tool_env.sh`, `install_mngr.py`, `workspace_bare_scripts/tool_env.py`
  (vendored byte-identically into `.agents/skills/update-self/python/update_self_skill/`,
  which the apply runs as a self-contained unit), and the boot-convergence units in
  `env.d/`.
- Cross-harness agent policy hooks (`agent_*.sh` / `agent_*.py`), wired in
  `.claude/settings.json` for claude, `.codex/hooks.json` for codex and
  `.grok/hooks/policy.json` (through `agent_grok_policy_guards.py`) for grok; pi's
  `.pi/extensions/policy_guards.ts` and agy's `agy_shim/bash` feed the same
  scripts the payload they read on stdin. See `tool-call-policies.md` for what
  each one enforces.
- Plugin provisioning: `install_agent_plugins.sh` (run by `setup_system.sh`)
  puts the agent plugins under `/opt/agent-plugins/` as local marketplaces, at
  commits it pins: code-guardian, and Anthropic's `frontend-design` under a
  marketplace of our own (`claude-code-plugins-pinned`, since Claude reserves
  the official name for GitHub sources). `.claude/settings.json` declares them,
  and Claude loads them in place, so no session or account installs anything
  and nothing is fetched at runtime; a pin bump reaches running workspaces when
  update-self re-runs `setup_system.sh`. `codex_update_plugin.sh` installs
  code-guardian into each mngr Codex agent's isolated home from the same local
  copy, after its config is written and before launch.
  Re-provisioning restores plugin enablement after mngr rewrites the config.
  Install failures warn without blocking launch; use `--strict` for verification.
  The marketplace source and plugin enablement are declared in the Codex agent
  type's `config_overrides`, which also turn off every other plugin (including
  those the ChatGPT account enables) and Codex's bundled skills. Existing
  reviewer settings still control gates; the worker's disabled review/CI/fetch
  gates are unchanged. mngr's existing workspace-trust consent governs hook
  execution.
- Session start: `session_start_sync.sh`, claude's and codex's `SessionStart`
  hook (wired in `.claude/settings.json` and `.codex/hooks.json`). It never
  relocks: it syncs the venv `--frozen` from the committed `uv.lock`, and when
  that lock has drifted from `pyproject.toml` it tells the agent so once.
- Claude status line: `claude_status_line.sh`, wired in `.claude/settings.json`. It prints
  nothing; it records each agent's live model state for the chat model bar.
- Utility scripts: `forward_port.py` (port registry), `message_chat.py` (send a
  message to a chat by its id through the chat app, with `mngr message` as the backoff; the in-workspace
  replacement for `mngr message <agent>`; `--create` makes a new chat there
  the same way, with `mngr create` as the backoff; `--interrupt` first restarts
  the chat's agent through the chat app's interrupt route, keeping its
  conversation, resending anything queued for it and rewriting its
  mngr-written files with the workspace's mngr unless
  `system/config/updates.toml` turns that off, with
  `mngr start --restart` as the backoff; `--recurrence-key KEY` starts the
  next recurrence of the recurring chat under that key through the chat app's
  `POST /api/recurring-chats/<key>/recurrences`, with no backoff: `--name`,
  `--label`, `--template` (`chat` when absent) and the message are the recipe
  and the opening message, and `--interrupt`, `--account`, `--adopt-chat` and
  `--request-id` (minted once when absent) the call's terms. It prints the
  route's answer as one JSON line and exits 0 for `started`, 9 for `refused`,
  and 1 for `failed` or `invalid`; it also exits 1, printing nothing, for a key
  it cannot accept, any other argument error, or a call left with no answer.
  It exits 2 when the chat app cannot take the call (it cannot be reached or
  has no such route), and the caller gives the update a chat of its own. A request whose connection
  dropped is repeated with the same request id, and from then on the script
  never exits 2), `rename_chat.py` (rename the
  chat under one title to another through the chat app's rename route, for an
  app whose display name changed; the `build-app` skill runs it),
  `workspace_bare_scripts/room_agent.py` (the `room` agent type's process: it
  reads what `mngr message <room>` types into its pane into the room's
  transcript, and is run by its path from `.mngr/settings.toml`),
  `workspace_bare_scripts/run_in_background.py` (run a
  command detached and, when it exits, send its exit code and output to the
  caller's own chat as a message that starts the agent's next turn, on any
  harness; how a lead waits for a worker's report; vendored byte-identically into
  `.agents/skills/update-self/python/update_self_skill/`, whose staged copy update-self waits
  through), `background_tasks.py` (the background tasks each chat is waiting
  on, one marker file per task under `data/.apps/chat/background_tasks/<chat-id>/`,
  written by `run_in_background.py` and by Claude's Stop hook; `list` and
  `is-busy` ask the chat app and fall back to the files; a thin entry point over
  the `system/libs/chat_background_tasks` library, which everything else imports),
  `claude_background_task_hooks.py` (Claude's Stop and SessionStart hooks,
  wired in `.claude/settings.json`, that record Claude's own background tasks as
  markers; the Claude-specific logic lives in this script, over the same
  library's markers),
  `with_secrets.py` (run a
  command with one `data/.secrets/<name>.env` file's variables in its
  environment; the one sanctioned reader of that directory, which
  `agent_secrets_guard.sh` enforces -- see the `connect-external-service`
  skill), `backup_lease.py` (take, renew, give
  back, read, or hold around a command the backup lease, the file under `/run`
  that keeps two backup operations apart; the workspace's own backup setup
  takes it, and the Imbue Studio app's restore, backup-service update and
  backup-store migration run this through `mngr exec`), `require_create_account.py` (the
  create gate), `refresh_workspace_view.py` (rebuild the user's view after the
  interface changes).
- Boot recovery: `minds_start_services_agent.sh`, `minds_lima_autostart.sh`,
  and `minds_container_start_hook.sh` (installed in the image as
  `/usr/local/bin/mngr-container-start-hook`, which mngr's container
  entrypoint runs on every container start to relaunch the services agent
  after a restart docker made on its own; it records the restart as a
  `container_restarted` event through
  `workspace_bare_scripts/record_container_restart.py`).
- The update dispatcher's tick: `update_dispatcher_tick.py`, one minute of
  `system/libs/workspace_update_control`'s dispatcher, which the
  `update-self-dispatch` cron line runs from the workspace root with the system
  `python3`. The shell's update routes write that line, and so does
  `install_update_dispatcher_cron.py`, which the bootstrap runs at every boot
  with the directory cron reads its drop-ins from.
- The changelog gate: `workspace_scripts/check_changelog_entries.py`. A changelog
  consolidation branch owes no entry.
- The ledger starter check: `workspace_scripts/check_ledger_starter.py` fails when
  the shipped `docs/VERSION_HISTORY.md` differs from update-self's
  `VERSION_HISTORY_STARTER`. Only the template's CI runs it (the
  `ENFORCE_LEDGER_STARTER` repository variable): a workspace's ledger holds its
  own entries.

Several of these are Imbue Studio's way into the workspace: the app runs them by path, with
arguments it fixes, and reads their output and exit codes. Which ones, and how, is the app's
workspace command contract (vendored by `fetch_mngr_assets.sh` from the pinned mngr commit).
`system/test_studio_command_contract.py` checks this checkout's paths and arguments against it,
though little of their output or exit codes, whenever a change touches what those commands
depend on. Keep those scripts' interface as the contract declares it; a change to it is made in
mngr.

Cohesive machinery lives in packages instead: the routines runner and its
cron env wrapper in `system/libs/routines/`, the Caretaker check in
`system/services/caretaker/`, the OOM entry points in
`system/services/oom_priority/bin/`, the terminal tmux helpers in
`system/apps/terminal/`, and the github-sync git hook in
`system/libs/github_sync/git_hooks/`.
