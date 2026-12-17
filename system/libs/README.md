# system/libs/

Support libraries: workspace packages that are neither apps (no window of
their own) nor background services (no supervised program of their own). Each
is a uv workspace member with its own `pyproject.toml`; see each package's
README for details.

- `ai_integration/` - Calling a model from code on one of the workspace's
  signed-in AI accounts: `complete()` and `run_task()` through each account
  type's CLI, or litellm on an API key (see the use-ai-integration skill).
  An app links it by editable path, a skill depends on `ai-integration`.
- `app_manifest/` - The app manifest (`system/apps/<package>/app.toml`) and
  app registry (`data/.state/apps.toml`) models every app is described by,
  and the `app-manifest validate-manifest` command.
- `app_error_scan/` - The survey behind the check-app-errors skill's scan, as
  typed results: the supervised programs that are not running and not expected
  to be stopped, the error lines of their logs grouped with counts and the
  newest timestamp, and the routines needing attention or succeeding while
  their logs report failures.
- `app_install/` - The `app-install` command: registers the apps the workspace's
  agent builds, keeps each one's record under `system/config/apps/`, and
  generates its supervisord program files and skill links from its manifest.
- `app_registration/` - Writes an app's row in the app registry: what
  `system/scripts/forward_port.py` runs, stdlib-only.
- `app_schema/` - The names of the app SDK (`imbue.app_sdk`, installed from
  the mngr commit `pyproject.toml` pins) under the package they had before
  it: an app's request guard, its route helpers, and the OpenAPI document
  built from its routes. Kept for apps built before the SDK, and as what
  an app built in the workspace depends on to get the workspace's SDK; a
  published app depends on the released `imbue-app-sdk` instead.
- `workspace_layout/` - The shell's layout routes as one typed client the
  apps share, and the agent-facing `uv run --no-sync workspace-layout` command that
  reads and arranges the desktop.
- `workspace_ui/` - The frontends' shared JavaScript library (source only,
  a member of the npm workspace at `system/package.json`): the design
  system's token layer, the shared components, and the browser-side app
  contract and embed modules the frontends build from.
- `workspace_voice/` - Dictation for the frontends (source only, a member of
  the same npm workspace): on-device speech recognition behind one engine
  interface, the speech detector, the streaming turn, the inference lane, and
  the engine worker every chat page shares.
- `latchkey_access/` - The latchkey gateway as a workspace program reaches it: the
  environment and header names of the agent-to-gateway contract, and `GatewayAccess`,
  which reads the environment and builds a request's URL and headers.
- `notification_sender/` - The one sender of the workspace's notifications:
  it gives each an id, posts it to the desktop through the latchkey gateway,
  and hands its inbox copy to the notification outbox service, or to the
  outbox's drop box while the service is down. Stdlib-only, so the notify
  skill's script imports it under a bare python3.
- `routines/` - Everything that runs on a schedule: the routine definitions
  under `system/routines/`, the scheduler, the runner for command runs and
  skill runs (automations), the run ledger, the cron env wrapper, and the
  `routines` command (see the manage-routines skill and the Routines app).
- `bootstrap/` - First-boot setup; then launches supervisord, which supervises
  the apps and services.
- `chat_background_tasks/` - The marker files recording the background tasks
  each chat waits on, and their readers.
- `disk_headroom/` - How much the workspace can still write to its disk: the
  filesystem's free space, or the room left under a cloud machine's disk
  quota when that runs out first, and the agent-facing
  `uv run --no-sync disk-headroom` command that reports it.
- `github_sync/` - The opt-in GitHub auto-push wiring (a git hook, not a
  daemon; see the github-sync skill).
- `mngr_cli_contract/` - Shared validator that checks mngr CLI argvs against
  the live mngr command tree.
- `onboarding_activity/` - One-way marker files recording what the workspace's
  owner has already done (finished the tour, used the phone layout, started a
  second chat), and the five onboarding items the onboarding checklist shows
  from them, four of which the chat's new-chat suggestions offer.
- `pytest_executable_tmp/` - Test-only pytest plugin that keeps a session's
  temporary files where a stub executable written there can run, or stops
  the session before any test starts.
- `pytest_workspace_env/` - Test-only pytest plugin that clears the
  environment an mngr agent runs with before any test code runs, and, with
  `DWT_REQUIRE_WORKSPACE_ENV=1` set, fails rather than skips any test (the CI
  job that runs the suites inside the workspace image sets it).
- `supervisord_client/` - The one client for supervisord's control socket:
  every program's state or one program's, starting, stopping and restarting a
  program, and applying changed program files (`supervisorctl update`).
  Stdlib-only, so the memory guard's programs and the bug-report collector
  import it under a bare python3.
- `tk_command_parsing/` - Parsing helpers for the vendored `tk` ticket
  tracker's command output.
- `workspace_backups/` - What a workspace says of its own backups and does
  with them: how the backup runs stand (read from the backup service's event
  log), how often they run, the list of the backups at its destination, and
  one backup streamed as a zip while the workspace builds it in bounded
  batches.
- `workspace_backup_setup/` - A workspace's own setup of its backups: a
  client names a destination through the shell's backup routes (or the
  workspace's initial data does), and the supervised `backup-setup` program
  makes the repository's password, initialises the repository, writes
  `restic.env` once that is ready, and tries again when it fails. Also what a
  client reads of the backups.
- `workspace_initial_data/` - The document a workspace is handed when it is
  created (its profile snapshot, timezone, update settings and backup
  destination), the `apply-initial-data` step the boot sequence runs to apply
  it, and how that stands for the shell's status route.
- `workspace_update_control/` - A workspace's updates as a client asks for
  them through the shell's update routes (start one, schedule one, skip a
  version, write the update settings, read it all), and the dispatcher cron
  runs every minute through `system/scripts/update_dispatcher_tick.py` to arm
  an update to the version the workspace's release channel is on, start a
  scheduled update, and watch over a running one. Stdlib-only, so the tick
  runs with no venv.

Apps live in `system/apps/`; standalone background services live in
`system/services/`.
