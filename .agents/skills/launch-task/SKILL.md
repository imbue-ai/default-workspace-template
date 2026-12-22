---
name: launch-task
description: Create a sub-agent to perform a larger task. Use when work is large enough to warrant a separate context, involves multi-file changes that benefit from verification before merging, runs long enough that the chat should not block on it, or benefits from isolation.
metadata:
  author: imbue
---

# Launching a task

Pick a short kebab-case slug `$NAME` for this dispatch (e.g.
`fix-login-bug`, `add-search-feature`). It is used for the worker name,
its branch (`mngr/$NAME`), and the local runtime path
(`data/.tasks/launch-task/$NAME/`). Names must be unique.

## Guidelines

- After a compaction, re-read `.agents/shared/references/lead-proxy.md` before
  you handle the worker's next report.
- Always include clear success criteria in the task description.
- When the user is waiting on the result, write those criteria as
  `.agents/shared/references/when-the-user-waits-on-a-worker.md` says: the
  worker shows its work at a milestone as soon as it does the job, and runs its
  tests after, unless the tests are the point.
- Background-poll the report file -- never block on it. The reply you
  need is a file appearing on disk, not the worker process exiting.
- Do not use `mngr wait` for completion signaling on these workers;
  it does not interact reliably with stop hooks or with the workers a
  worker launches. The report file is the contract.
- If a task fails (stuck report, or 30m poll timeout with no report and
  the worker wedged, or dead and not brought back by
  `.agents/shared/references/lead-proxy/dead-worker-recovery.md`), see
  `.agents/shared/references/lead-proxy/worker-failure.md` -- do not silently
  retry.
- If a worker is `STOPPED` with uncommitted work and its `archived_at` label
  is absent or empty, message it to continue with `create_worker.py reply`,
  which restarts it -- the worktree is preserved across the restart. One
  whose `archived_at` is set was stopped on purpose by its lead
  after a failure; leave it. See
  `.agents/shared/references/lead-proxy/dead-worker-recovery.md` for the manual
  salvage fallback when restart isn't viable.
- If a worker stops on its account's usage limit, or the chat app tells you
  this chat moved to another account and names workers still on the old one,
  move each with `create_worker.py switch-account --name <name>`. Never move a
  worker's session files or edit its env by hand.
- If `launch` refuses a taken name, destroy that worker
  (`create_worker.py destroy --name <name>`) if it is finished with, or pick
  another name.
- If the task references gitignored files outside the runtime dir,
  declare them with `source_artifacts_dir: <dir>` in the task
  frontmatter -- `create_worker.py launch` pushes that directory automatically.
- A worker's report is written for you, not the user: say what they can now do,
  never what was tested, found or fixed.

## Steps

0. Open a single tk step for the whole delegation
1. Write the task file
2. Launch the worker
3. Background-poll for the worker's report
4. Handle the report

## 0. Open a single tk step for the whole delegation

The progress view treats each delegation as **one** step in your timeline, regardless of how much work the sub-agent does internally. Before doing anything else, create one step record that names the work in user-facing terms (what gets done, not who does it; "background agent" is the user's word for the worker if it must come up, never "sub-agent" or "worker") and start it. `tk create --step` prints `Created <id>: <title>`; use that id literally in `tk start`/`tk close`:

```bash
tk create --step "<plain-english description of the outcome, e.g. Rebuild the login flow> (in the background)"
# -> Created cod-step-XXXX: Rebuild the login flow (in the background)
tk start cod-step-XXXX
```

The sub-agent will use its own `.tickets/` for its own internal progress — that work renders in the sub-agent's chat, not yours. Don't try to surface the sub-agent's individual steps in your timeline; the user can open the sub-agent's chat if they want that level of detail.

When the sub-agent finishes (Step 4 below), close your step. The closing summary describes the *work you did* — e.g. "Briefed a background agent on the dark-mode toggle fix and reviewed its result." — not the outcome. Save the actual outcome / result for your final assistant message to the user.

```bash
tk close cod-step-XXXX "Briefed a background agent on the <task> and reviewed its result."
```

## 1. Write the task file

Write a clear task file with YAML frontmatter followed by the human-readable
task description. The frontmatter contains `finish_report_path` (where the
worker writes its report).

```bash
mkdir -p data/.tasks/launch-task/$NAME
{
cat << FRONTMATTER_EOF
---
finish_report_path: data/.tasks/launch-task/$NAME/reports/report.md
---
FRONTMATTER_EOF
cat << 'BODY_EOF'

# Task: <title>

## What to do
<description of what needs to be done and why>

## Context
<any relevant context: file paths, prior attempts, constraints>

## Success criteria
<what "done" looks like -- be specific; for work the user waits on, also
what the first milestone shows>

## Reporting back
Follow `.agents/shared/references/worker-reporting.md` for the full
report procedure: parse this task's frontmatter for `TASK_FILE` /
`LEAD_WORK_DIR` / `FINISH_REPORT_PATH`, then write your report body to a
file and deliver it with the launcher's `report` subcommand, which writes
the report and copies it into the lead's checkout for you:

`create_worker.py report --task-file "$TASK_FILE" --type <gate|status> --name <name> --body-file <body-file>`

Substitutions for this task:

- `<TASK_FILE>` -> the `task_file` path stamped in this file's frontmatter
- Valid `name:` values: `question` (a mid-flight gate, valid at any
  point of any run), `done` / `stuck` (terminal).
- Milestones (`type: milestone`, any name; non-blocking) follow
  `worker-reporting.md`'s "Milestone reports": a file under
  `milestones/` beside `report.md`, delivered the same way; its
  `<RUNTIME_REPORTS_DIR>` is `dirname "$FINISH_REPORT_PATH"`.

For a mid-flight `question` gate, stop your turn after delivering the
report -- the lead's reply arrives as a message in your chat and you
resume. For terminal statuses, the run ends. A milestone is the
exception: it never stops your turn -- deliver it and carry straight on.
BODY_EOF
} > data/.tasks/launch-task/$NAME/task.md
```

## 2. Launch the worker

`.agents/skills/launch-task/scripts/create_worker.py launch` runs the worker lifecycle: `mngr create`,
which copies the runtime dir in, and the task message. Run it in the foreground so a
failed launch surfaces immediately.

**Commit any pending changes first.** The worker is created from your committed
HEAD and is given nothing uncommitted, so uncommitted work never reaches it.
Commit -- never stash (stashed work gets lost during multi-agent coordination)
-- then launch. Files the user left unsaved (a draft, a note) are pending
changes too: commit them unchanged, in a commit of their own, which keeps them
exactly as they are. Never hide a change from git (an excludes file, injected
git config) to get a launch or a check through.

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
    --name $NAME \
    --template worker \
    --runtime-dir data/.tasks/launch-task/$NAME/ \
    --task-file data/.tasks/launch-task/$NAME/task.md
```

`launch` stamps this task file's own path as `task_file`, your chat's id as
`lead_agent` and your own agent id as `lead_agent_id` into its frontmatter before
sending it (and, once the worker has it, the worker's own chat id as
`worker_chat_id`), and labels the worker with the same `lead_agent` and
`lead_agent_id` and `runtime_dir=<the runtime dir>`, so the worker knows
exactly where its task file is and who to report to, and a later `destroy`
knows where its runtime dir lives. The same steps apply when you are yourself
a worker: your worker's runtime dir and report land in your worktree, and
you are its lead.

If the task references gitignored files outside the runtime dir, set
`source_artifacts_dir: <dir>` in the task frontmatter; `launch`
pushes that directory into the worker's worktree automatically.

**Optional `--branch`.** Omit it (the default) and the worker gets a fresh
`mngr/$NAME` cut from your HEAD. Pass an existing branch name (`--branch
mngr/some-branch`) to have the worker check *that* branch out directly, so its
commits extend work you already built up rather than starting from HEAD -- the
branch must not be checked out in another worktree when the worker is created.
The full mngr `[BASE][:NEW]` spec is accepted and handed to `mngr create`
verbatim; see the flag's `--help` for the grammar. Whatever you pass, the branch
to merge from is whatever mngr reports the worker actually landed on -- read back
from the created agent (`read_worker_branch`), not guessed from the spec, and not
assumed to be `mngr/$NAME`.

## 3. Background-poll for the worker's report

Poll with `create_worker.py await`, started through
`system/scripts/workspace_bare_scripts/run_in_background.py`, and continue with whatever else you were
doing. `await` reads `finish_report_path` from the task file
(`data/.tasks/launch-task/$NAME/reports/report.md`), blocks until the worker writes
it back, then prints the report. `--name $NAME` is required so the poll also
watches the OOM shed ledger: if the worker's own agent is shed for memory
pressure (so it will never report until revived), the poll surfaces that
promptly and actionably (exit code 75) instead of waiting out the full timeout.

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name $NAME \
    --task-file data/.tasks/launch-task/$NAME/task.md
```

You own this poll for the lifetime of the dispatch. Without it, gate
reports never reach the user and the worker deadlocks waiting for a
reply. `run_in_background.py` returns at once; when `await` exits, the report
arrives in your chat as a message that starts your next turn, on any harness.
Handle it then, not by blocking on the poll.

Once it has printed a report, `await` archives it under
`data/.tasks/launch-task/$NAME/reports/consumed/`, so the poll path is
clear for the worker's next push and you never move a report by hand.

## 4. Handle the report

Follow `.agents/shared/references/lead-proxy.md` for parsing the
report's frontmatter (`type` + `name`), deciding whether to answer a
gate yourself vs. escalate to the user, re-arming the poll after a gate
(the report is already archived), and acting on terminal statuses
(`done` -> merge the worker's branch; `stuck` or 30m timeout without a
report -> diagnose worker liveness per
`.agents/shared/references/lead-proxy/liveness.md`, then surface to the user per
`.agents/shared/references/lead-proxy/worker-failure.md` if the worker is genuinely wedged).

Flow-specific substitutions when reading `lead-proxy.md`:

- Worker name: `$NAME`
- Branch: `mngr/$NAME` by default, or whatever branch mngr reports the worker is on when `--branch` was passed
- Task file (pass to `create_worker.py await --task-file`): `data/.tasks/launch-task/$NAME/task.md`
- `finish_report_path`: `data/.tasks/launch-task/$NAME/reports/report.md`
- Reports dir (for `<REPORTS_DIR>`, i.e. `dirname finish_report_path`): `data/.tasks/launch-task/$NAME/reports/`
- Consumed dir (where `await` archives each report it prints; a milestone
  keeps its own file name there): `data/.tasks/launch-task/$NAME/reports/consumed/`
- Milestones dir: `data/.tasks/launch-task/$NAME/reports/milestones/`
- Gate names: `question` (mid-flight; default-escalate to the user
  unless you can answer from context).
- Milestone names: any name; non-blocking -- read
  `.agents/shared/references/lead-proxy/milestones.md` and handle the
  milestone as it says (provisionally merge the pinned `commit:` or defer it,
  then re-arm the poll; `await` has already archived the file either way, and
  the worker keeps working regardless).
- Terminal statuses: `done` (merge, then `create_worker.py destroy --name
  $NAME`); `stuck` (failure flow, ending in `create_worker.py stop --name
  $NAME`).
