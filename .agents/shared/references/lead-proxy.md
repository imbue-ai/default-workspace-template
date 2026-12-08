# Lead-side proxy flow

How a lead drives its worker to completion, answers its gates, and applies its
finished work. The skill that sent you here supplies the
substitutions: the worker's name, its branch, the task file, the reports
directory, and which gate names and terminal statuses apply.

**None of this machinery reaches the user.** Leases, polls, `await`, milestones,
merges, review gates and worker names are how the work gets done, not what got
done, so they belong in no chat message and no progress step -- "Fresh, no lease.
Merging the milestone" names plumbing nobody can see. Say what changed, or nothing.

Two things to settle before you launch, when they apply:

- **You are a worker yourself**, leading a worker of your own (an intermediate
  lead). Everything below holds unchanged, and
  `.agents/shared/references/lead-proxy/intermediate-lead.md` adds four rules:
  read it before you launch.
- **The launcher's copy of the runtime dir to the worker went wrong, or you are
  writing a sync of your own.** `launch` makes that copy itself, so no lead
  runs `mngr rsync` by hand;
  `.agents/shared/references/lead-proxy/rsync.md` has the command and why each
  flag is there.

A reference this file names without a directory sits beside it.

## Contents

- Polling for the next report
- Do not interrupt more recent user work
- Parsing the report
- Deciding: answer gate yourself vs. escalate
- Before a merge
- Terminal status: act and stop polling
- After the go-live: one line to the user
- Putting an applied pass back

## Polling for the next report

Poll for the report file with `create_worker.py await`, started through
`system/scripts/workspace_bare_scripts/run_in_background.py`:

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name <WORKER_NAME> \
    --task-file <TASK_FILE>
```

`await` reads `finish_report_path` from the task file's frontmatter, blocks
until that file appears, prints its contents, and exits 0.
`run_in_background.py` returns at once and runs it detached; when `await`
exits, its exit code and everything it printed arrive in your chat as a
message, and that message starts your next turn. Use it whatever your harness:
most harnesses' own background tools do not wake you, and this works on every
one. `--name <WORKER_NAME>` is required (the same name you passed to
`launch`) so the poll also watches the OOM shed ledger. `--timeout` defaults to
`30m`; pass e.g. `--timeout 60m` to re-arm with a longer wait.

The message is a `<background-task-report>`: its `Exit code:` line is
`await`'s, and its `<output>` is what `await` printed -- the report contents,
YAML frontmatter (`type`, `name`) plus a body. The chat shows the user only its
one-line summary. Read the exit code first:

- **0** -- a report was printed and archived. Go to "Parsing the report". A
  milestone file under `<REPORTS_DIR>/milestones/` comes back the same way.
- **124** -- the timeout tripped with no report. That has not shown a failure:
  a long stage (the test gate, a large implementation) can legitimately exceed
  30 minutes on a healthy worker, and a worker whose session died is a crash to
  recover, not a failure to surface. Read
  `.agents/shared/references/lead-proxy/liveness.md` and follow it before you
  invoke the failure flow.
- **76** -- `await` watched the worker end its turn with no report and nothing
  pending. Diagnose it the same way, at once rather than after the timeout.
- **75** -- the worker's own agent was **shed by the OOM daemon** to relieve
  memory pressure: it will not report until revived. This is not a worker bug.
  Free memory with the user per `freeing-memory.md` first, since a revival
  into the same pressure is shed again, then revive the
  worker by nudging it to continue with `create_worker.py reply --task-file
  <TASK_FILE> -m continue`, whose send relaunches a shed agent. You do not need
  to resend the task: it survives in the worker's conversation history, and a
  SessionStart hook already tells the revived worker it was paused, so it
  re-checks state before continuing. Free memory the same way whenever a
  worker's `question` gate reports that a test command was shed: a rerun into
  the same pressure is shed again.

`await` is a generic poll-until-file primitive; the gate cycle below is this
flow's *use* of it. A caller that launches one tightly scoped agent and waits
for one finish report, with no gate handling, uses the same `await`, or the
synchronous `create_worker.py launch-sync` wrapper.

### Never sleep on a worker

Once the poll is armed, **end your turn**: its message wakes you with the
report in seconds, while a `sleep N` is a guess at someone else's finishing time
and every second between the report landing and the sleep expiring is dead time
on the critical path. Ending your turn is safe -- while the poll runs, your
chat is busy (the chat shows it waiting on a background task, not done), and a
worker that is busy, or has a live worker of its own, never counts as idle,
so the liveness check will not mistake you for a wedged one.

**A worker's report is never polled.** Sleeping on a `find` over its reports
directory, on `mngr list`, or on `mngr capture` of its pane is the
same guess in a different command; an armed `await` plus ending the turn is the
only sanctioned wait on a worker.

With several workers out, arm one poll per worker before ending the turn. Each
poll's message wakes you separately, so you act on whichever reports first and
merge it while the others are still running.

## Do not interrupt more recent user work

If the user gave you a more recent task since launching the worker, finish that
task first. The report's message is informational -- act on it once the
user's current request is complete.

## Parsing the report

Parse the YAML frontmatter: `type` (`gate`, `milestone`, or `status`) and `name`
(skill-specific). The body is the worker's message, to the user unless its
guide makes you its reader (an outline). A `milestone` report also carries
`commit:` and `branch:`. Then, by `type`:

- `gate`: "Deciding: answer gate yourself vs. escalate".
- `milestone`: the worker is not asking for anything; it committed something
  usable and carried on. Read
  `.agents/shared/references/lead-proxy/milestones.md` and follow it: by
  default you merge the commit the report pins, make it usable, tell the user
  in one line, and re-arm the poll. Its "Rolling back a provisional merge" is
  what you follow when the user rejects a milestone you merged.
- `status`: "Terminal status: act and stop polling".

If the file does not parse (no frontmatter, unknown type, truncated), treat it
as a terminal failure.

You never move a report by hand: the `await` that printed it already archived
it into `<REPORTS_DIR>/consumed/` (timestamped, named by its `type` and `name`;
a milestone keeps its own file name), so `finish_report_path` is clear for the
worker's next report and the reports directory is clean for the next pass.

## Deciding: answer gate yourself vs. escalate

On `type: gate`:

- **Answer yourself** for implementation details: script structure, naming
  conventions, which utility to reuse, file layout, agentskills.io compliance,
  or anything you can determine from reading files or applying your skill's own
  guidelines.
- **Escalate to the user** for user intent, scope, subjective preference, or
  domain knowledge you do not have, and only when the chat does not already
  settle it. Ask one question, in the user's terms, with the answer you would
  pick; never forward the worker's report in its place. Only the user's reply
  to that question answers it. A reply about something else is not a yes:
  answer that message, ask again in the same reply, and keep the gate open
  until they answer. Never forward a new request, or an earlier approval of
  something else, to the worker as a yes.
- **`outline-approval` is yours to answer, always.** The worker wrote the
  outline for you. Correct what it could not know (a standing rule of the
  user's, how its output will be read, what changed since it started), answer
  its questions from the chat, and approve the rest. It reaches the user in
  two cases only:
  - it carries a cost or time estimate the user will incur (a metered
    pipeline, a paid API): that is a spend decision, so give them the estimate
    and get their approval;
  - it is an emergent update's design, which nobody discussed with the user,
    and it changes what they see or what the creation does (its outline says
    whether it does): tell them the change in a line and get their yes.

  A question in it that only the user can answer is asked on its own, in one
  line. You answer the rest, and the outline itself is never forwarded.
- **`question`**: answer it from the chat, the task file or the repo when they
  settle it, and ask the user only when they do not.
- **Mix**: when a gate bundles something for the user with questions you can
  answer, answer yours and ask the user only theirs.
- **`final-creation`**: read
  `.agents/shared/references/lead-proxy/final-creation-gate.md`, which says how
  to answer it and how to read the `done` that follows it.

A worker's report addresses the user directly unless its guide makes you its
reader, as for an outline. When you answer, write
your reply in the user's voice and forward it to the worker's chat. Write
"approved" or "the user confirmed" only when the user's own reply says so: a
gate you answer yourself carries your decision, not a claim about what the user
said.

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
    --task-file <TASK_FILE> -m "<reply, in the user's voice>"
```

`reply` addresses the worker by the agent id `launch` stamped into the task
file's frontmatter (`worker_agent_id`) and sends through the chat app
(`system/scripts/message_chat.py`, which falls back to `mngr message` on its
own when the chat app cannot take the message); never message a worker by its
mngr name.

To escalate, ask the user, wait for the user's reply, then forward it the same
way.

After forwarding, re-arm the background poll and end your turn.

## Before a merge

Two rules hold before any merge from the worker's branch, the one on `done` and
a milestone's. Your skill may add checks of its own, and says where they run.

- **Wait out an editing lease.** If the merge changes an app or a service and
  another agent holds its editing lease (an open or in-progress `editing
  service <name>` ticket in `tk ready`, or `editing critical app <name>` for a
  critical app; see `update-app`'s "One editor at a time"), do not merge or
  refresh mid-edit. Re-check about once a minute until the lease is released,
  then continue.
- **Abort a conflicted merge when your skill has a catch-up rule.** If the
  merge itself conflicts and your skill says how a worker catches its branch
  up, `git merge --abort` and follow that rule: the worker resolves the
  conflict on its own branch and verifies the result, so the resolution lands
  tested. With no such rule, resolve the conflict manually on `done`; a
  milestone's conflicted merge is aborted and left unmerged
  (`.agents/shared/references/lead-proxy/milestones.md`).

## Terminal status: act and stop polling

On `type: status`:

- `name: done` -- read its `Undeclared couplings:` and `Flaky tests:` lines
  (and, for an app's crystallize pass, its `Phone:` and `Sharing:` lines)
  from its body. A body that is only "Committed on branch" or "Verified on
  branch", with no other line, comes from a worker launched under the earlier
  guides: read `.agents/shared/references/lead-proxy/final-creation-gate.md`
  first. If it lists
  `Undeclared couplings:`, they are built-in defects (a built-in suite
  observes a path nothing declares, so the test selector missed it): add them
  to the pass's single report per `report-built-in-issues.md`. If it lists
  `Flaky tests:`, the worker left them unfixed: a test of a built-in suite is
  a built-in defect and goes in that same report; a test of a creation the
  workspace built goes in a regular ticket (`tk create`), so it is fixed later
  rather than lost with the report. If its `Phone:` or `Sharing:` line names
  something the worker could not fix, that goes in a regular ticket the same
  way.
  If its `Retention:` line names a limit, look at that store as it is now,
  before you merge. When applying the limit would remove records the store
  holds, ask the user first, in one line saying what would go, and merge only
  on their yes. On a no, send the worker their answer with `create_worker.py
  reply` and re-arm the poll: it changes the limit and reports again. A lead
  that is itself a worker skips this check and carries the line into its own
  `done` ("After the go-live: one line to the user").
  Its `User will notice:` and `Decisions made:` lines are what you tell the
  user once the work is live ("After the go-live: one line to the user").
  Then, after the checks in "Before a merge", merge the worker's branch:
  ```bash
  git merge --no-ff <WORKER_BRANCH>
  ```
  No fetch is needed first: the worker runs in a linked worktree of this same
  repository, so its branch already exists in the shared ref store (and a
  `git fetch . <WORKER_BRANCH>:<WORKER_BRANCH>` would be refused anyway while
  the worker's worktree has the branch checked out).
  Any commits you already provisionally merged from this branch at a milestone
  are ancestors of HEAD, so this merge brings only the remainder.
  If the merge changed a `pyproject.toml` or `uv.lock` (a new skill's `python/`
  project, a dependency added to a skill or an app), bring the venv up to date
  before running anything from it; `uv run --no-sync` never installs:

  ```bash
  git diff --quiet HEAD^1 HEAD -- '*pyproject.toml' uv.lock || uv sync --all-packages --frozen
  ```
  On a clean merge, destroy the worker before your skill's go-live, and close
  any tracking ticket where your skill says to (at once, when it defines no
  go-live):
  ```bash
  uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name <WORKER_NAME>
  ```
  Destroy takes the worker's own workers with it and keeps what you may
  still need: the branch `mngr/<WORKER_NAME>`, the transcript (under
  `$MNGR_HOST_DIR/preserved/`), and the runtime dir of every worker it
  launched, relocated into your tree at the same paths. It prints one outcome
  line per agent and exits non-zero if any could not be destroyed; report that
  rather than retrying blindly.
  A merge that conflicts is handled as "Before a merge" says.

- `name: stuck`, or the 30m timeout tripped without a report arriving -- follow
  `.agents/shared/references/lead-proxy/worker-failure.md`: surface the report
  body (or its absence) to the user, point at the branch and worker agent, then
  stop the worker (and its own workers) so no process stays behind:
  ```bash
  uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py stop --name <WORKER_NAME>
  ```
  Its branch, worktree, and transcript stay for inspection. A timeout is
  the same once the liveness diagnosis says the worker is wedged, or dead
  with a recovery that did not bring it back.

- `name: no-update-needed` (or other skill-specific benign no-op terminals) --
  the worker decided there was nothing to do. Close any tracking ticket and
  destroy the worker exactly as on `done`, with nothing to merge; do not
  invoke the failure flow. Optionally surface the one-sentence reason to the
  user.

In every status case the report is already in `<REPORTS_DIR>/consumed/`, with
nothing for you to move.

### Resuming after the user overrides a failure

When the user answers a `stuck` report with a decision (apply it anyway, an
answer to what blocked the worker), resume the same worker rather than
finishing its task yourself. Re-take whatever preconditions your skill holds
for a pass (a lease, a run record), then send it the decision:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
    --task-file <TASK_FILE> -m "<the user's decision>"
```

The send brings the stopped worker back in its worktree with its conversation
intact, and `reply` blanks the `archived_at` label the stop set, so a later
crash of it is restarted like any other
(`.agents/shared/references/lead-proxy/dead-worker-recovery.md`). Then re-arm
the `await` poll and end your turn.

## After the go-live: one line to the user

A `done` whose body carries `User will notice:` and `Decisions made:` lines is
applied without the user approving it. Once your skill's go-live has run, tell
them in one line what they can now do, in their terms
(`user-facing-language.md`), and never ask them to approve it. What else the
line carries comes from those two lines:

- **`User will notice:` names a change**: say what is different, and offer to
  put it back.
- **A change marked "not asked for"**: name it.
- **`Decisions made:` lists a choice**: name the choice and the alternative on
  offer.
- **`User will notice: nothing`, and no decisions**: say only that the thing
  is now tested and sturdier, with no offer to put anything back.

> Your roadmap sync is tested now and keeps working when Linear is slow.
> Nothing else about it changed.

> The digest is something I can re-run now. It skips emails with no text,
> which you didn't ask for, and keeps the last 90 days of digests. I can put
> either back the way it was.

A lead that is itself a worker has no user to tell: it carries those lines,
and any `Retention:` line, into its own `done`.

## Putting an applied pass back

When the user wants a pass you applied put back, revert its merge, then run
your skill's go-live again so that what runs is what is on disk:

```bash
git revert -m 1 <the merge commit of the worker's branch>
```

A pass you merged in parts (a milestone, then `done`) has one merge commit per
part: revert them newest first. Bring the venv up to date as after the merge
when a revert changed a `pyproject.toml` or `uv.lock`.

If later work built on the pass and a revert conflicts, `git revert --abort`.
Tell the user it cannot be put back cleanly because later changes rely on it,
and offer to change the part they do not want instead.
