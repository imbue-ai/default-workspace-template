# host_backup

Background service that continuously backs up the whole home tree
(`/home/user`) to a remote restic repository (Imbue Studio's backup store,
a restic REST server, by default).

Distinct from the opt-in `github_sync` service, which only ships git commits
to a GitHub orphan branch as a fine-grained checkpoint. `host_backup` covers the whole
home tree (code, worktrees, agent state, chat sessions, logs, the workspace's data) and
pushes to an encrypted restic repo on cheaper object storage.

## Slow backups

A backup's time follows how many files and directories restic walks, not how
many bytes changed. It checks every entry against the previous snapshot, and
under gVisor each check costs a few hundred microseconds, so a home tree of a
million entries takes five minutes or more every hour even when only a few
dozen files changed. A slow backup therefore almost always means a large tree
that nothing excludes, usually something that can be rebuilt: a cache,
downloads, extracted archives, clones.

1. Confirm it. A backup that takes longer than `slow_backup_threshold_seconds`
   (default 300) records a `BACKUP_SLOW` event, at most once a day, carrying
   `duration_seconds` and restic's counts. Every tick's
   `RESTIC_BACKUP_SUCCEEDED` event has the same numbers: `duration_seconds`,
   and restic's `summary` as the last JSON line of `stdout`
   (`total_files_processed`, `files_new`, `files_changed`, `files_unmodified`).
   A long duration with nearly every file unmodified means the tree is too big,
   not that too much changed.
2. Find the tree. `uv run --no-sync host-backup-heavy-dirs` (from `/home/user/workspace`)
   lists the latest snapshot and prints the directories holding at least 2% of
   its entries, nested under their parents. On a large snapshot it takes a
   minute or two, so run it in the background and read its output afterwards.
   It counts what the backup actually held, with every exclude applied.
3. Exclude what can be rebuilt:
   - A directory an app owns and can rebuild on demand: the app creates an
     empty `.nobackup` file in it when it creates the directory. The backup
     then keeps only that file. This is the fix to make in the app itself; see
     "Keep rebuildable data out of the backup" in
     `.agents/skills/harden-worker/references/data-and-storage.md`. (`CACHEDIR.TAG` is
     deliberately not honored: uv writes one into every virtualenv and tool
     environment, which a restore could not refill.)
   - Anything else, or until the app is changed: add a pattern to
     `extra_excludes` in `data/system/backup.toml`, e.g.
     `extra_excludes = ["**/data/.apps/pr-review/repos"]`. Do not use
     `excludes` for this: setting it replaces the built-in defaults.
4. Check the result. Saving `backup.toml` starts a backup at once; its
   `total_files_processed` should have dropped by the tree's size.

Excluded data is not restored. A restore deletes whatever its snapshot lacks,
so whoever owns an excluded directory must rebuild it when it is missing.

Old snapshots still hold the excluded tree, and the daily `restic prune` walks
every tree they hold until they age out (monthly snapshots are kept for two
years). To drop it from history now, rewrite the snapshots with the same
pattern. This permanently removes those paths from every backup, so ask the
user first:

```
supervisorctl stop host-backup
set -a; source /home/user/workspace/data/.secrets/restic.env; set +a
restic rewrite --dry-run --exclude '**/data/.apps/pr-review/repos'
restic rewrite --forget --exclude '**/data/.apps/pr-review/repos'
restic prune
supervisorctl start host-backup
```

`rewrite` has no counterpart to the `.nobackup` marker, so a marked directory
is rewritten out of history by its path pattern.

## Behavior

- Single long-running tick loop run as the `host-backup` supervisord program
  (defined in `system/supervisord.conf.d/host-backup.conf`, started by supervisord after `bootstrap`).
  Restart policy: `autorestart=true`.
- The repository is created (and keyed) by the workspace's own `backup-setup`
  program (`system/libs/workspace_backup_setup`), not by host_backup: a client
  names where the backups go and supplies the storage credentials, and
  `backup-setup` makes the repository's password, which is its single key,
  runs `restic init`, and writes `restic.env` only once the repository is
  ready. An Imbue Studio from before that program makes the password and runs
  `restic init` from outside the workspace, and injects the file. host_backup
  just backs up to the existing repository -- it does not probe-then-init.
- Each tick reads two optional on-disk inputs:
  - `data/system/backup.toml`: purely *user* settings -- backup interval,
    retention, exclude patterns. Optional: when absent the service runs on
    built-in defaults. Loading is tolerant: unknown keys (including the
    stale `[snapshot]` section pre-refactor bootstraps keep writing) and
    malformed values are logged and skipped -- they never crash the service
    or block the remaining valid settings.
  - `data/.secrets/restic.env`: the repository address + all secrets --
    `RESTIC_REPOSITORY` (the only source of the repo URL), `RESTIC_PASSWORD`
    (this workspace's repository password), and any backend credentials
    restic reads from the environment: `RESTIC_REST_USERNAME` /
    `RESTIC_REST_PASSWORD` for the backup store (a `rest:` repository), or e.g.
    `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` for an S3 backend. Written
    by the workspace's `backup-setup` program, or injected whole by an Imbue
    Studio app from before it (and by a current one's restore); a missing file
    means backups are not configured.
    `restic.env` is gitignored (rides nothing). `backup.toml` is *not*
    gitignored (everything under data/ is), so it survives via these restic
    backups themselves when
    that is enabled.
- A tick only runs once both `RESTIC_REPOSITORY` and `RESTIC_PASSWORD` are
  set in `restic.env`. Backend credentials are not gated by host_backup --
  restic reports its own error if the chosen backend needs one that is
  missing.
- Storage quota. When the repository is a `rest:` URL, the tick first asks the
  server `GET <repository>_usage` (with the `RESTIC_REST_*` credentials; see
  `host_backup/usage.py`). Imbue Studio's backup store answers with the
  account's usage, its soft quota, and the hard limit past which it refuses
  data uploads with a 507. Any other REST server (a 404), or a store that does
  not answer, means no quota information and the tick proceeds. Over the soft
  quota, the tick takes no backup: it records a `backup_skipped_over_quota`
  event, runs the retention `forget`, and runs `restic prune --max-repack-size
  <half the headroom between the two limits>`, so the prune's transient growth
  (it writes the repacked packs before deleting the old ones) always fits under
  the hard limit; every tick repeats that until the account is back under the
  soft quota, then backs up normally. An upload the store refuses anyway (a
  race, or a tick that could not ask) fails the backup at once -- restic treats
  a 507 as permanent -- and the `restic_backup_failed` event carries
  `reason = "quota_exceeded"`, which the system monitor shows as out of backup
  storage.
- Before the snapshot is taken, the tick runs env-converge's capture in-process
  (best-effort; each of its probes has its own timeout) so the environment record
  (`~/.mngr/plugin/env-converge/`) inside the backup describes the packages
  installed at backup time. apt is already event-fresh via its
  `DPkg::Post-Invoke` hook; this refreshes the probe-based sources (npm
  globals, uv tools), which are otherwise only captured at boot -- without it,
  a restore onto a fresh base would silently drop anything installed since
  boot. A capture failure emits an `env_record_capture_completed` event with
  `success=false` and never blocks the backup.
- Snapshot method ("backup capabilities", detected in memory by the service
  itself at startup -- never configured; see `host_backup/capabilities.py`):
  - `btrfs_local`: take a `sudo btrfs subvolume snapshot -r` directly into
    `<btrfs-mount>/snapshots/current/` (lima).
  - `outer_trigger`: write a `request.json` into `/mngr-snapshot/` (a
    docker volume shared with the outer VPS) and wait for the outer
    `snapshot_helper.service` to drop a matching `result.json` (vps-docker).
    Each tick snapshots into a uniquely-named path
    `<btrfs-mount>/snapshots/<timestamp>` -- never a reused path. Under the
    sandbox's file gofer a reused path serves a stale, deleted subvolume, so
    only the first post-boot backup would capture data; unique names avoid
    that. As soon as restic has finished reading, the snapshot is deleted by
    name via a `cleanup` request that carries the snapshot name as `target`,
    so no snapshot exists between ticks: the local snapshot is only restic's
    consistent read source (history lives in the repository), and a retained
    one would pin the copy-on-write delta of everything deleted since it was
    taken -- under the slice data disk's quota, space the workspace could not
    reclaim until the next tick. A leftover from a crashed tick is swept the
    same way before the next snapshot is taken. The snapshot is checked for
    the subtree restic is about to read (`read_subpath`, `home`) before restic
    runs: without it the tick fails a step later with restic complaining about
    its own arguments, saying nothing about the snapshot they came from, so a
    missing subtree instead aborts the tick with a `snapshot_failed` event
    naming what the snapshot does hold.
  - `direct`: no snapshot; restic reads `/home/user/.mngr/` directly (plain docker;
    intended for testing).
- `backup.toml` also carries `verification_disabled` (default `false`): the
  Imbue Studio app's per-workspace switch for its own verification of
  this service. The app sets it through the shell's backup verification route
  and reads it; the service itself ignores it and keeps backing up either way.
- Restic is run with `--exclude` for each entry in `backup.toml`'s
  `excludes` list (default: `**/.venv`, `**/node_modules`, etc) followed by
  its `extra_excludes` list (default empty; for adding patterns without
  restating the defaults), and with `--exclude-if-present .nobackup`, which
  keeps only the marker file of any directory holding one. Rust's
  regenerable caches (`~/.cargo/registry`, `~/.cargo/git`,
  `~/.rustup/toolchains`, `~/.rustup/downloads`) are excluded by default while
  the user-data parts of those trees (`~/.cargo/bin` binaries, config,
  credentials, rustup's `settings.toml`) ride the backup.
- `backup.toml`'s `backup_interval_seconds` is also what a client sets through the
  shell's backup settings route, and `host-backup-now` has a route of its own
  (`system/libs/workspace_backups`): both come down to a write of `backup.toml`,
  which this service already answers with a tick.
- Restic runs from inside the directory it reads and backs up `.`, so each
  snapshot stores that tree at its root. `--pack-size 16` pins the pack size
  (restic's default target) on the backup and on the prune's repack, so no
  upload approaches the backup store's request body limit. restic only skips re-reading an
  unchanged file when the previous snapshot holds it at the same path inside
  the snapshot, and `outer_trigger` reads every tick from a new timestamped
  path, so an absolute source would never match and every tick would re-read
  the whole home tree. `--group-by ''` makes the newest snapshot the parent
  (the recorded path still changes every tick), and `--ignore-inode` compares
  files by size and mtime only. A restore reads the tree from `<snapshot>:/`;
  older snapshots hold it under their recorded absolute path instead.
- Every restic command runs with `GOMAXPROCS=1` and
  `RESTIC_READ_CONCURRENCY=1`, so a backup or prune uses one core and reads
  one file at a time. This is the only lever that works everywhere: gVisor
  (remote workspaces) ignores `nice`, and rejects `ionice` outright.
- After every successful backup, `restic forget --group-by '' --keep-within 1h
  --keep-hourly N --keep-daily M --keep-weekly W --keep-monthly O` runs
  (cheap, index-only). `--keep-within 1h` keeps every snapshot taken within an
  hour of the newest, so an extra tick in the same hour (a service restart, a
  changed `restic.env`, a manual backup) cannot thin away a snapshot that a
  user may be restoring at that moment.
  Grouping is disabled because restic applies the keep-* policy per group and
  its default grouping (`host,paths`) would put every snapshot in a group of
  its own -- `outer_trigger` reads each tick from a uniquely-named snapshot
  path, and a container rebuild changes the hostname -- so the whole
  repository (which belongs to this one workspace) is thinned as a unit. At
  most once per `prune_interval_hours` (default 24) we additionally run
  `restic prune` (the slow data deletion step); gated by
  `data/.state/last-restic-prune` (a timestamp file under data/, covered by
  the opt-in GitHub sync when enabled).
- The outer loop never exits. Every exception is logged with full traceback
  to loguru and as a `tick_error` event in the jsonl stream; the loop
  continues to the next tick.
- A hard `minimum_backup_gap_seconds` (default 60) gap is enforced between
  successive backup attempts, so a config that's being mutated constantly
  cannot spam restic / the error log.
- Stale-lock recovery: a `restic backup`, `forget` (retention or restore-marker
  age-out) or `prune` blocked by an existing repository lock triggers
  `restic unlock` -- which removes only *stale* locks, never one a live process
  holds -- and one retry. `forget` and `prune` need an exclusive lock, which
  restic refuses while any other lock exists, so the non-exclusive lock a
  backup killed with its container leaves behind blocks them while new backups
  still succeed. Without this, a single stale lock would fail the blocked step
  on every tick indefinitely.
- Repeated-failure escalation: consecutive failed ticks are counted (reset on
  any success). Once the count reaches a threshold (3), each failing tick also
  emits a `backup_repeatedly_failing` event and logs at error level, so a
  multi-day outage leaves a loud, durable signal rather than passing silently.

## Reactive config reloading

The script polls `backup.toml` and `restic.env`'s mtimes every
`config_poll_interval_seconds` (default 15). If either file changed since
the last reload, the next tick fires immediately (subject to the minimum
gap). While a tick is running, polling is suspended; the script re-checks
once on completion and starts the next tick if either mtime advanced
during the run.

## Manual trigger

`uv run --no-sync host-backup-now` waits for any in-progress backup to finish (so
your latest changes are guaranteed to be captured), bumps `backup.toml`'s
mtime, then tails `events/backup/events.jsonl` for the triggered tick's
terminal event and prints it. Terminal means *any* event that ends a tick, not
just the two restic outcomes: a tick that never reaches restic
(`tick_skipped_due_to_missing_secrets`, `snapshot_failed`) or that dies in the
loop's outer catch (`tick_error`) resolves the wait too, so the command returns
as soon as the tick is over rather than waiting out its `--timeout`.

Exit codes let a caller that takes a backup as a precondition distinguish the
outcomes without parsing the event: `0` for `restic_backup_succeeded`, `3` for
`tick_skipped_due_to_missing_secrets` (backups are not configured, so there is
no restore point), `4` for `backup_skipped_over_quota` (the account is out of
backup storage, so the newest restore point is the previous one), `1` for any
other tick outcome, and `2` when no outcome was
observed at all -- either no terminal event arrived before the timeout, or the
events log could not be located in the first place (see below), in which case
nothing was triggered either. Nothing is triggered when the in-flight backup is
still running at the timeout, either.

Only the newest tick to start counts as in flight: the service runs one tick at a
time, so an earlier tick with no terminal event was killed mid-run (an OOM shed, a
services restart) and will never finish. The service records such a tick as
`tick_abandoned` when it starts again, and the wait for a triggered tick skips that
record and reports the restarted service's first tick instead, which backs up again.

`uv run --no-sync host-backup-now --check` triggers nothing and waits for nothing: it reads
the newest tick outcomes back from the log (from the last rotated file too, while
the current one holds no success yet), prints them as JSON (`newest_outcome`,
`newest_success_at`, `age_seconds`, `max_age_seconds`, `inflight_tick_id`), and
exits `0` when a `restic_backup_succeeded` is within two backup intervals (a healthy
service's newest success is at most one interval plus one run old), `3` when the
newest tick ended for missing secrets, `4` when it was skipped for lack of backup
storage, `1` otherwise (the service is down, or its
ticks fail), and `2` when the events log cannot be located. The update-self skill
runs it before an update, as the check that a restore point exists.

The service writes its events under the *primary* agent's state dir (it
inherits `MNGR_AGENT_STATE_DIR` from the bootstrap shell that started
supervisord). A non-primary agent (e.g. a launched sub-agent) that runs
`host-backup-now` would otherwise tail its *own* state dir and never see the
completion event, so it would hang until `--timeout`. To avoid that, the
service publishes its resolved events dir to a host-stable pointer at
`$MNGR_HOST_DIR/host_backup/service_events_dir` on startup, and
`host-backup-now` reads that pointer (falling back to its own events dir when
no pointer exists yet, which is correct when the caller is the primary agent).

## Events

Structured events at `$MNGR_AGENT_STATE_DIR/events/backup/events.jsonl`:
- `capabilities_detected` (once at service startup)
- `backup_started`, `snapshot_created`, `snapshot_failed` (the snapshot step
  aborted the tick before restic ran), `snapshot_deleted` (one per deleted
  snapshot -- `outer_trigger` may emit several per tick when it sweeps leftovers)
- `restic_backup_succeeded`, `restic_backup_failed` (whose `reason` is
  `quota_exceeded` when the backup store refused the upload for lack of storage)
- `backup_skipped_over_quota` (the account is over its soft storage quota, so the
  tick freed space instead of backing up; carries `used_bytes`,
  `account_used_bytes`, `quota_bytes`, and `hard_limit_bytes`; ends the tick)
- `backup_repeatedly_failing` (escalation alarm after N consecutive failures)
- `backup_slow` (a backup took longer than `slow_backup_threshold_seconds`;
  at most once a day, gated by `data/.state/last-slow-backup-notice`; see
  "Slow backups")
- `forget_completed`, `prune_completed`, `prune_skipped`
- `config_reloaded`
- `tick_skipped_due_to_missing_secrets`, `tick_error`
- `tick_abandoned` (at startup, for a tick the previous run was killed in)

Each restic command's stdout / stderr is captured into the matching
`*_succeeded` / `*_failed` event for forensic debugging, capped at 16 KB per
field: `restic backup --json` emits a progress document per tick, so an
uncapped capture grew the log by megabytes a day. The head and tail of a capped
field are both kept, with a marker naming how much was dropped, so the
command's opening lines and its final summary both survive.

At the start of a tick, once the log has reached 8 MiB, the runner renames it
to `events.jsonl.<timestamp>` and keeps only the two newest such files, so the
log stays bounded. Rotating only there keeps each tick's events in one file.
`mngr events` reads the rotated files alongside the current one;
`host-backup-now` follows the file it opened across a rotation.

## First-run setup

In the Imbue Studio app the whole `data/.secrets/restic.env` is written for you
when you pick a backup provider on the create form -- the workspace's
`backup-setup` program makes the repository's password, initializes the
repository (`restic init`, keyed solely by that password) and writes the file,
or an Imbue Studio from before that program does all three from outside the
workspace. For Imbue Cloud
backups it holds `RESTIC_REPOSITORY=rest:https://<backup store>/<user>/<workspace>/`
plus `RESTIC_REST_USERNAME` / `RESTIC_REST_PASSWORD`. To configure
backups by hand instead, populate
`data/.secrets/restic.env` with `RESTIC_REPOSITORY` (e.g.
`s3:https://<endpoint>/<bucket>`), the backend
credentials (e.g. S3 access keys), and a `RESTIC_PASSWORD`, and initialize
the repository yourself (`restic init`) before the first tick -- host_backup
does not create the repository.

## Stable contract (Imbue Studio backup-service updates)

The Imbue Studio desktop app can inject a newer version of this service into a
running workspace by checking out `system/services/host_backup/**` at the `minds-v<X>`
tag matching the app version, committing it with the subject
`backup-update: minds-v<X>` (a convention like `update-self:` -- tools that
classify built-in vs. user code match on it), running `uv sync`, and
restarting the `host-backup` supervisord program. Tags are fetched from an
`official` git remote owned by Imbue Studio that always points at the canonical
template repository (`https://github.com/imbue-ai/default-workspace-template.git`);
Imbue Studio creates or repoints that remote idempotently, and the `upstream` remote
name stays reserved for the update-self machinery. Drift *detection* compares
against a fixed minimum required tag (bumped by Imbue Studio only when a newer
service is actually required), so a workspace at or above the minimum is
never flagged even when the app is newer. For that mechanism to stay sound,
the following are stable contracts that must NOT be changed by edits to this
library alone:

- the `[program:host-backup]` block in `system/supervisord.conf.d/host-backup.conf`,
- this package's registration in the root `pyproject.toml` uv workspace,
- the `host-backup` / `host-backup-now` entry points,
- the set of event types that end a tick (`TICK_TERMINAL_EVENT_TYPES` in
  `host_backup/events.py`): the Imbue Studio desktop keeps its own copy
  (`apps/minds/imbue/minds/workspace_programs/backup_support.py` in the mngr
  repo) to tell an in-flight tick from a finished one, so a new terminal event
  type must land there too.
- what the workspace's `backup-setup` program calls
  (`system/libs/workspace_backup_setup`), which keeps running across an update
  that puts an older or a newer version of this service in place:
  `RESTIC_ENV_PATH` and `parse_restic_env_file(content)` in
  `host_backup/config.py`, and `init_repo(env_overrides)` and
  `run_restic(args, *, env_overrides, timeout_seconds)` in
  `host_backup/restic.py`. Every release has them in that shape.

- what `system/libs/workspace_backups` reads, which answers how the backup runs
  stand, starts a backup, sets how often they run, and lists and exports backups,
  across an update that puts an older or a newer version of this service in place:
  - the file that names this service's events directory,
    `$MNGR_HOST_DIR/host_backup/service_events_dir`;
  - the members of an event that library reads: `type` and `timestamp` of
    every event, the `CAPABILITIES_DETECTED` this service writes once as it
    starts among them, `tick_id` of every event of a tick, `reason` and `stderr`
    of a `RESTIC_BACKUP_FAILED`, and `error_message` of a `SNAPSHOT_FAILED` and a
    `TICK_ERROR`;
  - `backup_interval_seconds` as a top-level key of `backup.toml`;
  - that a change of `backup.toml`'s modification time starts a tick.
  From this release on, every release keeps them.

Dependency changes are absorbed by regenerating `uv.lock` on the workspace
with a plain `uv sync`. `host_backup/config.py` additionally keeps no-op
backwards-compatibility shims for the names pre-refactor bootstraps import
at boot; they are removable only once all pre-refactor hosts have rotated
out.

## Restore

Out of scope for v1. To restore manually:

```
set -a; source /home/user/workspace/data/.secrets/restic.env; set +a
restic snapshots
restic restore <snapshot_id> --target /var/tmp/restored
```
