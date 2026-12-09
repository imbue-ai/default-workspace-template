# Answering the worker's `question` gate (SKILL.md Step 4)

The shared mechanics of answering a worker are in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/lead-proxy.md`
(worker `update-self`, branch `mngr/update-self`, reports dir
`data/.tasks/update-self/reports/`).

A `question` is one of four things, and its first line says which. You answer
the first two yourself. You answer the third too, and reach the user only
where it says so. The fourth always ends the pass with a decision for them.

## Contents

- Answering and re-arming
- 1. A genuine, unresolvable merge conflict
- 2. The worker's scope escape hatch
- 3. A gate command shed for memory
- 4. A customization the update cannot keep (a hold)
- A hold ends the pass with a decision

## Answering and re-arming

For the first three kinds: reply with `create_worker.py reply --task-file
data/.tasks/update-self/task.md -m "..."`, re-arm the poll
(`launching-the-worker.md`, section 5) and end your turn. If the report file
is still in place after the poll delivered it, consume it before you reply
(`older-workspaces.md`, "Consuming a report by hand"). If `reply` is rejected
as an invalid choice, send the reply as `older-workspaces.md` ("Sending the
worker a message without `message_chat.py`") says.

## 1. A genuine, unresolvable merge conflict

Decide it yourself. The default is to **keep this workspace's current
behavior**: preserve the local customization, fold in what upstream adds
around it, and take the release's side only where no local intent is at
stake. Record every decision (the file, what was kept, what the release's
version would have changed): the results message presents each with the
alternative still on offer. A conflict where *every* resolution breaks
something the user built is not a merge question; it is the hold below.

## 2. The worker's scope escape hatch

A process question from its Step 4a, 4b, 4c or 4d: whether its impact
analysis runs, whether a validation item runs, whether and at what scope the
review gates run, or whether a changed file needs the agents restarted. Answer
it by the rule it names, as written. Where the rule is silent, the fallback is
more coverage, never less (for 4d, a restart). A `select-tests` output is not
silence: what it printed for a commit is that commit's whole gate.
Escalate to the user only if it contains a real question of their intent.

**A failing test the worker believes the merge did not cause** is a 4b
question too. Its rule: a failing test holds back the worker's `done` unless
it fails the same way on the workspace before the update or on the release
alone, and the worker asks because neither reproduced the failure. Decide
from what it ran. When that shows the failure comes from something the merge
did not change (the test failing another way before the merge, or a cause
outside every file the merge changed, pulled-in ones included, that the
worker names and shows), answer that the test is pre-existing and goes in the
report as one, with that evidence.
Otherwise answer that the failure holds: the worker fixes it or reports
`stuck`. Where the evidence leaves it open, it holds.

## 3. A gate command shed for memory

The worker is asking for room to rerun. Before you free it, read
`freeing-memory-for-an-update.md`, which says what this pass may stop and how
much further a scheduled pass may go. Free it yourself, then reply with what
you stopped and the free memory the workspace's memory listing reports
*after* it.
Memory pressure is never a reason to narrow the gate, so never answer by
telling the worker to skip or trim one.

It reaches the user only when the licence is spent and the room is still not
there. Then ask them, naming what is left to stop and what stopping it costs
them. Record the wait with the staged copy's `run-status hold --detail "<one
plain line>"` while you ask, and clear it with `run-status resume` when they
answer. The worker keeps its branch and waits; this is not a hold.

## 4. A customization the update cannot keep (a hold)

The worker's Step 4b verdict: something the user built that the update
**cannot keep**, after the worker genuinely tried to re-fit it. This is the
one gate that reaches the user, and it ends the pass. A cosmetic shift (the
widget moved but still works) is not a hold: it applies unattended and is
named in the results message with an offer to restore.

An app the worker could not convert to a record is one: the update lands
only once every app the workspace built has one. The options to put to the
user are what keeps the app (a person declaring how it runs, which the
worker could not) and removing it: deleting its directory under
`system/apps/` and its program file, and its row in the app registry
(`python3 system/scripts/forward_port.py --remove --name <name>`), which
keeps its data under `data/.apps/<name>/`. `app-install uninstall` removes
only an app with a record, so it cannot remove this one.

## A hold ends the pass with a decision

Nothing waits for the user's answer holding a lease or a live worker, however
long they take. In this order, each command on its own:

1. Record the verdict. The detail line is shown in the app, so write it for
   the user:

   ```bash
   python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
       run-status verdict NEEDS_DECISION \
       --detail "<one plain line: what they built that the update cannot keep>"
   ```

2. Stop the worker, keeping it. Its branch `mngr/update-self`, its worktree
   and its conversation are what re-land the update once they decide, so
   never destroy it or delete the branch here:

   ```bash
   mngr stop update-self
   ```

   The poll re-armed when they answer must wait for the worker's reply, not
   return this hold again: if its report file is still in place, consume it
   as `older-workspaces.md` ("Consuming a report by hand") says.

3. Run teardown's opening commands (`teardown.md`, "Every ending"). They drop
   the history bridge, bring back any chat this pass paused, and start any
   app it stopped for memory: the user may take days over this decision, and
   the workspace has to run as usual while they do. Then release the
   `updating workspace` lease: `tk close "$UPDATE_LEASE_ID" "Waiting on the
   user's decision."`. Leave the tracking ticket open; the re-land closes it.

4. Read `results-message.md` ("The decision message") and compose the
   decision message from their point of view as it says, show this chat as
   teardown ends ("Show the user this chat"), and end your turn.

Their answer, whenever it comes, arrives in this chat: follow
`resuming-after-a-decision.md`.
