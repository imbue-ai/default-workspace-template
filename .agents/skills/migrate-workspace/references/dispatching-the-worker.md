# Dispatching the worker (SKILL.md Step 6)

Follow this top to bottom once both backups are collected.

## Open the tracking ticket

```bash
mkdir -p data/.tasks/migrate-workspace
tk create "migrate-workspace" -t task \
    --acceptance "data, creations, jobs, and agents transferred; paths rewritten; apps and jobs registered; verified"
```

Note the id it prints, then `tk start <ticket-id>` as its own tool call.

## Record the user's answers

Write every answer from Step 5 to `data/.tasks/migrate-workspace/decisions.md`
before you launch: each collision, each unmerged branch and its agent, each
directory outside the checkout and each gitignored file that comes over,
each unsorted `data/.state/` entry the user chose to bring, and each deleted
chat the user named. Open it with the source workspace's name,
and, for a shared source, say that it is shared and list what the user
confirmed may be carried across. The worker reads nothing else of what the
user said.

## Write the task file

An **unquoted** frontmatter heredoc, then a **quoted** body so its backticks
stay literal. `<OLD>` is the source's `agent_id`, and the rest are what
`detect-layout` and Step 2 reported:

```bash
{
cat << FRONTMATTER_EOF
---
finish_report_path: data/.tasks/migrate-workspace/reports/report.md
source_workspace_id: <OLD>
source_repo_root: <repo_root>
source_host_dir: <host_dir>
source_layout: <layout>
ssh_dest: <user>@<host>:<port>
branch_point: $(git rev-parse HEAD)
FRONTMATTER_EOF
cat << 'BODY_EOF'
---

# Task: migrate the old workspace in

## What to do
Follow the worker guide at
`.agents/skills/migrate-workspace/references/worker.md` end to end. After a
compaction, re-read that guide, then the reference its current step names.
The lead has already taken backups, resolved the baseline diff, and settled
every collision and branch decision with the user; its answers are in
`data/.tasks/migrate-workspace/decisions.md`. The brokered SSH key is at
/tmp/mind_key; you may re-request the grant yourself if it lapses (script
exit 3).

## Reporting back
Per `.agents/shared/references/worker-reporting.md`: write the body to a file
and deliver it with the launcher's `report` subcommand. Valid `name:` values:
`question` (a genuinely undecidable case; valid at any point of the run),
`done` / `stuck` (terminal). `<TASK_FILE>` ->
`data/.tasks/migrate-workspace/task.md`.
BODY_EOF
} > data/.tasks/migrate-workspace/task.md
```

## Launch, then arm the poll

Launch with the plain `worker` template, then poll in the background:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
    --name migrate-workspace --template worker \
    --runtime-dir data/.tasks/migrate-workspace/ --task-file data/.tasks/migrate-workspace/task.md

python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name migrate-workspace --task-file data/.tasks/migrate-workspace/task.md --timeout 90m
```

Once the poll is armed, end your turn: its message wakes you with the
worker's report. Re-arm it the same way after every report you answer.
