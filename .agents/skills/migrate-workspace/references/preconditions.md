# Preconditions (SKILL.md Step 3)

Four checks, in this order, once the single-flight check has passed and
before the baseline diff reads the source's tree. `<port>`, `<user>` and
`<host>` are Step 2's. `<source-repo-root>` is the `repo_root` that Step 4's
`detect-layout` reports: run that command first if you have not yet (it only
reads, and Step 4 gets its cached answer), and if it reports `unknown`, go
to Step 4 now.

## Back up both sides, in the background

A backup runs for minutes, and nothing in Steps 4 and 5 depends on one. Start
both, then carry on detecting the layout and building the inventory while
they run:

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Back up this workspace" \
    --task-dir data/.tasks/migrate-workspace/backup-this -- \
    uv run --no-sync host-backup-now --timeout 600
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Back up the old workspace" \
    --task-dir data/.tasks/migrate-workspace/backup-source -- \
    ssh -i /tmp/mind_key -p <port> <user>@<host> \
    'cd <source-repo-root> && uv run --no-sync host-backup-now --timeout 600'
```

Step 6 collects them, since it dispatches the first thing that writes
anything. Each task dir's `exit_code` and `output.log` hold a finished
backup's result, and a dir with no `exit_code` yet is a backup still running.
A result message for a backup you have already collected needs nothing more.

When you collect them:

- Each `output.log` should have `restic_backup_succeeded`.
- **The source's backup reports `tick_skipped_due_to_missing_secrets`**: the
  source has no restore point. Tell the user plainly and get their explicit
  go-ahead. This is a warning, not a gate: the migration only ever reads the
  source.
- **The source's backup timed out having printed nothing, or exited 2 at
  once**: read `references/pre-declutter-layout.md` ("The 30-minute `host-backup-now`
  hang") and read the tick's real outcome off the events log as it says,
  before you conclude anything. Until you have, treat it as the case above.

## Is this workspace actually fresh?

Compare its own tree against its own template base:

```bash
git log --first-parent --format='%H %s' HEAD
git diff --name-status "$(python3 .agents/shared/scripts/agents_shared/resolve_template_base.py)"
```

If nothing but the template base is there, go on without a word. If it
already carries content, **stop and confirm**, naming the risk: migrated
files can collide with what is already here, and collisions in app wiring are
not resolved automatically.

## Pin the source's state

If the source has uncommitted work, ask, then commit it *there* as an
ordinary commit so the baseline diff sees a stable tree. An auto-push to the
old workspace's own sync repo is expected and harmless.

## Recommend quiescence

Ask the user to let you stop the source's *agents* (not its host, which SSH
needs up) so the tree cannot shift mid-copy: `ssh ... 'mngr stop <agent>'`
for each non-primary agent. A decline is fine: anything that shifts is
re-synced during verification (Step 8).
