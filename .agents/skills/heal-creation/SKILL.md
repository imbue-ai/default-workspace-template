---
name: heal-creation
description: "Fix an existing creation that errored or delivered a wrong result. This applies to skills, apps, and services. Invoke at turn-end, after the failure was worked around to satisfy the user's request."
metadata:
  author: imbue
---

# Healing a broken creation

This is the **heal** lead of the creation lifecycle. An existing creation
should have delivered the correct result but did not; you dispatch a harden
worker to reproduce the incident, find the root cause, apply a minimal fix and
re-run scenarios. You apply the finished fix and tell the user what changed;
nothing asks them to approve it.

Standing instructions:

- **Heal at turn-end.** Do not interrupt in-flight work to invoke it: the
  user's original request is already delivered, with the failure worked
  around, and the heal worker produces a quieter follow-up commit.
- **One incident, one pass.** A heal pass covers every creation the failure
  spans, with one worker: when an app broke because of how it calls a skill, or
  two apps disagree about what they exchange, heal them together rather than
  dispatching a pass per creation. The fix often has to change both sides, and
  two workers would each see only half of the failure.
- **Never fix inline.** Healing always runs in the background worker. Commit
  pending changes, the user's unsaved files included (in a commit of their
  own), then dispatch. Never stash a change or hide it from git.
- **After a compaction**, re-read the shared references below before you handle
  the worker's next report.

## When NOT to heal

- The creation worked fine; the request was genuinely out of its scope -- that
  is an `update-creation` situation, not a heal.
- The user asked for the fix itself. That is a change: make it live and
  ratify it with `update-creation`, whose worker hardens your fix instead of
  diagnosing the fault again.
- The failure was one-off and transient (network hiccup, rate limit).
- You are unsure why it failed. Finish the user's request, gather evidence, then
  decide if heal applies.
- The creation is a critical app (the shell, the chat, the terminal, or an app
  whose manifest says `critical = true`) and the fix can wait for a preview:
  take the `update-app` skill's careful flow. A heal of one is a live edit of
  the served tree at your own risk: there is no preview, no kept rollback
  point, and no notice behind it, so a wrong fix takes the user's surface down
  with nothing to undo it but your next edit.

## Steps

1. Name the pass and open a tracking ticket, after the single-flight check
2. Write the task file
3. Launch the worker and poll. *Ends the turn each time the poll is armed.*
4. Merge, go live and tell the user, on `done`

Three shared references carry the detail, and each step names the section it
needs:

- `.agents/shared/references/harden-lead.md`: the dispatch steps this skill
  shares with `update-creation` and `crystallize-creation`.
- `.agents/shared/references/harden-contention.md`: one pass per creation, and
  the checks before a merge.
- `.agents/shared/references/lead-proxy.md`: polling, answering gates, acting
  on the worker's terminal status.

## Step 1: Name the pass and open a tracking ticket

`$CREATIONS` lists every creation the pass heals as `<type>:<name>`, and
`$SLUG` names the pass: the creation's own name when there is one, otherwise a
short kebab-case name for the failure (`roadmap-sync`). The worker
(`heal-$SLUG`), its branch and the runtime dir
(`data/.tasks/harden/heal-$SLUG/`) follow from the slug:
`.agents/shared/references/harden-lead.md` ("Names and paths") has the format
and all of them.

Then read `.agents/shared/references/harden-contention.md` ("Before dispatch:
one pass per creation (single-flight)") and
`.agents/shared/references/harden-lead.md` ("Single-flight check"), and run
the single-flight check for every creation in `$CREATIONS`: the first has the
command, and the second says what each outcome means for you. Dispatch only if
no pass is in flight on any of them, or `harden-contention.md` had you
supersede the ones that were.

Then open the ticket. Its title and description are read by other chats'
single-flight checks (`harden-lead.md`, "The tracking ticket"):

```bash
mkdir -p data/.tasks/harden/heal-$SLUG
TICKET_ID=$(tk create "heal $CREATIONS" -t bug -d "Worker: heal-$SLUG" \
    --acceptance "task file written; worker launched; worker DONE; branch merged")
echo "$TICKET_ID"
```

Then, in its own call:

```bash
tk start <ticket-id>
```

## Step 2: Write the task file

Before you write the task file, read
`.agents/shared/references/harden-lead.md` ("The task file"): it explains the
frontmatter fields and the rules for the body. For a heal, `diff_base` is your
`HEAD` at dispatch: the fix does not exist yet, so the worker's own commits are
the whole diff. The body describes the failure and anchors the worker's search
with verbatim quotes (the user's request, the failing command or error, any
tool output that exposed the misbehavior).

```bash
cat > data/.tasks/harden/heal-$SLUG/task.md << TASK_EOF
---
finish_report_path: data/.tasks/harden/heal-$SLUG/reports/report.md
scope_file: data/.tasks/harden/heal-$SLUG/scope.json
diff_base: $(git rev-parse HEAD)
operation: heal
creations: $CREATIONS
---

# Task: heal \`$CREATIONS\`

## Incident summary
<2-5 sentences: what the user asked for, how the creations were invoked, how
they failed, what you did to work around it.>

## Anchors (verbatim quotes)
The worker uses these with \`mngr transcript\` to locate the incident. Include
the user's request that invoked them (verbatim), the failing output /
exception / wrong result (verbatim), and any clarifying quote about expected
behavior.
<paste quotes here, one per bullet.>

## What the fixed creations must do
<the contract each healed creation must honor -- what input shapes should work,
what outputs are correct. Describe success; the incident itself is above.>

## What to do
Invoke the \`harden-worker\` skill. It reads \`operation\` and \`creations\` from this frontmatter and follows the
matching references: reproduce the failure, find the root cause, apply a minimal fix,
and re-run 2-3 fresh scenarios.
Report to the lead per its reporting protocol.

## Success criteria
- The incident reproduces against the current creations before the fix.
- The fix addresses the root cause, not a symptom.
- The fresh scenarios pass after the fix.
TASK_EOF
```

Fill in the real content; do not leave placeholders.

## Step 3: Launch the worker and poll

Commit any pending changes first; a dirty tree, even from unrelated changes, is
never a reason to do the fix inline (`harden-lead.md`, "Launching the worker").

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
    --name heal-$SLUG \
    --template worker \
    --runtime-dir data/.tasks/harden/heal-$SLUG/ \
    --task-file data/.tasks/harden/heal-$SLUG/task.md
```

Arm the poll, then end your turn:

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name heal-$SLUG \
    --task-file data/.tasks/harden/heal-$SLUG/task.md \
    --timeout 90m
```

Before you act on the poll's first message, read
`.agents/shared/references/lead-proxy.md` and
`.agents/shared/references/harden-lead.md` ("Polling and proxying"), which has
the names the first asks you for. Handle each report as they say, and re-arm
this poll after every gate. For a heal:

- A heal has no gate of its own: no outline, and nothing asks the user to
  approve the finished fix. A `question` gate can arrive at any point.
- Terminal statuses: `done` (Step 4); `stuck` (read
  `.agents/shared/references/lead-proxy/worker-failure.md` and follow its
  failure flow, which stops the worker).

## Step 4: Merge, go live and tell the user

On `done`:

1. Read `.agents/shared/references/harden-contention.md` ("Before merge:
   lease, freshness, conflicts") and run its checks before the merge: wait out
   any foreground editing lease on an app or service in the pass, confirm the
   branch is still fresh, and never resolve a conflicted merge yourself. A
   stale or conflicted pass goes back to its worker to catch up to your
   `HEAD`, and its next `done` comes back through these same checks. Then
   run `harden-lead.md`'s check ("Before a merge: records the user already
   has").
2. Read `.agents/shared/references/lead-proxy.md` ("Terminal status: act and
   stop polling"), then merge `mngr/heal-$SLUG` and destroy the worker
   (`create_worker.py destroy --name heal-$SLUG`) as it says for `done`.
3. Read `.agents/shared/references/harden-lead.md` ("Merge, then go live by
   type"), then go live for each creation in the pass by its type.
4. Close the ticket:

   ```bash
   tk close "$TICKET_ID" "Healed $CREATIONS -- worker branch merged."
   ```
5. Before you tell the user the pass is finished, read
   `.agents/shared/references/harden-lead.md` ("Telling the user what
   changed"): it says what your line carries from the report's `User will
   notice:` and `Decisions made:` lines.
