# Apply outcomes, records, and rollbacks

What this pass does on each exit of `update_self.py apply`, what to tell the
user, and which verdict ends the pass. What each exit means for any caller of
the apply (the closing stderr lines and their follow-ups, the
`provision-incomplete` and `emergency.json` records, an interrupted apply, the
phase timings line) is in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`.
Each exit's section below opens by naming the part of it to read first.
`applying-the-update.md` runs the command and sends you here with the code.

## Contents

- Exit 0 -- applied
- Exit 2 -- automatically rolled back
- Exit 3 -- emergency
- Exit 1 -- precondition; nothing changed
- Needs a decision -- nothing applied
- The machine did not take its update -- nothing changed
- An interrupted apply
- Rolling back on request
- Migration-required updates
- Which verdict ends the pass

## Exit 0 -- applied

First read "Exit 0: applied" in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`:
three closing lines change what this exit means, and each names a follow-up.

The update is landed and recorded in `docs/VERSION_HISTORY.md`, and the
environment advanced to the merged apt snapshot (summarize the env-converge
delta in plain language). A warning that the ledger could not be committed, or
that `env-converge upgrade` failed, is one of the non-fatal warnings that
section describes: carry out its follow-up or surface it.

An apply that re-synced the workspace venv then runs `mngr upgrade` on every
chat and background agent stopped at that moment, the ones Step 5b paused
included: each gets mngr-written files that match the new mngr and stays
stopped. A running one is never named, but the chat app is up by then, so a
chat that something starts between the pass's listing and its upgrade (a
message to a stopped chat, the main chat's wake) can be restarted by `mngr
upgrade` itself, outside the chat app. Each outcome is one `agent upgrade:`
line: such a chat's reads `upgraded <chat> (restarted: ...)`, and one mngr has
no upgrade for reads `skipped <chat>: ...`. A `warning: agent upgrade:` line
(an agent whose upgrade failed, or the pass itself timing out or not running)
changes nothing about the landing and needs nothing from you: the update stays
applied, and that agent keeps its old files. A running chat or background
agent gets the new files when Step 5c's `restart-agents`
(`after-the-apply.md`) restarts it. `upgrade_agents = false` in
`system/config/updates.toml` turns this pass off, and the rewrite on those
restarts with it.

## Exit 2 -- automatically rolled back

First read "Exit 2: automatically rolled back" and "The phase timings line"
in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`.

The update did not land.

**You judge the retry; nobody is there to ask.** Read the cause from the
stderr and the `apply phase timings:` line, then:

- **A local resource cause** (a step shed for memory, a full disk, a step that
  outlived its budget on a loaded workspace; a pre-flight boot the memory guard
  stopped says so in the failure line itself): read
  `freeing-memory-for-an-update.md`, lessen the load first under its licence
  (pause more chats with `run-status stop-chats --agent <name>`, stop the
  browser and windowless apps, prune caches, worktrees and old snapshots),
  then retry.
- **A network cause** (a download, `npm ci` or `uv sync` that could not reach
  its registry): retry once.
- **A cause you fixed** (a state repair, not a code change), with the failing
  step now passing when you run it yourself: retry once. Fixing it by hand
  means a step of this flow broke, so it is one of the defects SKILL.md 5d
  escalates.
- **Anything else**, or a retry that fails again: no retry. That includes a
  critical app of the user's that fails its probe: it blocks the update, and
  the results message says so.

A retry goes back to the worker, which still holds its branch and its
validation; it is never a re-run of the same apply (below). First release the
`editing critical app` leases you took for the apply, each `tk close` as its
own command: a retry is a catch-up round, and Step 5b takes them again right
before the next apply. If the `done` you applied is still in place, consume
it (`older-workspaces.md`, "Consuming a report by hand"). Then send the
worker the cause and the retry
(`applying-the-update.md`, "Messaging the worker", reads the exit code),
re-arm the poll, and audit the `done` it sends back (Step 5a) before Step 5b
applies again:

```bash
MESSAGE="The apply rolled back: <the cause, one plain line>. Retry per Step 8 of your worker guide, catching up to $(git rev-parse HEAD), then report done again."
WORKER_ID=$(sed -n -e 's/^worker_chat_id: *//p' -e 's/^worker_agent_id: *//p' data/.tasks/update-self/task.md)
python3 system/scripts/message_chat.py "$WORKER_ID" -m "$MESSAGE"
```

Only a worker that is gone takes a fresh pass (`launching-the-worker.md`, with
the same `$REF`, the lease and the run record carried over). Nothing retries
beyond these rules, and nothing retries unwatched: a pass that fails after
your best effort records `run-status verdict REFUSED --detail "<what failed,
one plain line>"` at once, so the app shows the failure immediately.

The message you compose carries three things, in order: **the workspace is
safe** ("the update hit a problem while being applied, so I automatically
undid it -- everything is back exactly as it was, and nothing is broken");
**what failed**, in plain terms, at whatever level of cause the stderr
established, with what you already tried; and **the way forward**: what would
have to change before another attempt can succeed.

The rolled-back merge cannot be applied again, so the worker's retry -- like
any later pass, to this release or a newer one -- reverts the rollback commit
on its branch (the worker guide's Step 1): git counts the reverted content as
already merged, so a plain merge lands only what the target changed since.
The apply refuses a merge ref that leaves the rollback in place (exit 1,
nothing changed), naming the commits to revert.

## Exit 3 -- emergency

First read "Exit 3: emergency" in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`:
it says where the pre-apply copies are, and that clearing `emergency.json` is
part of the repair.

Escalate immediately, and record `run-status verdict STUCK --detail "<what
failed, one plain line>"`. The repair, and clearing `emergency.json` once the
workspace is healthy again, are as that section says.

## Exit 1 -- precondition; nothing changed

First read "Exit 1: precondition, nothing changed" in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`:
the stderr says which precondition failed.

With the other chats paused, a dirty tree or a refused fast-forward means
something wrote after the pause (the user, or a chat they woke). Neither makes
the worker's validation worthless. The chats stay paused while you release
the `editing critical app` leases you took for the apply (Step 5b takes them
again right before the next one), then go back into
`applying-the-update.md`: save the new changes as its section 3 saves the
paused chats' work, then run its section 1's fast-forward check again. If
`HEAD` moved, catch the worker up to it as that section does and apply its
new `done`; if not, apply the branch as it is. Never destroy the worker to
re-dispatch, and never build the catch-up merge yourself: the worker's merge
is the one its validation covers.

Anything else makes you wait far longer than an apply takes, so bring the
chats back first (`run-status resume-chats`, without `--landed`, and with
`--wip-commit <sha>` when Step 5b's save made a commit) and let the next pass
through Step 5b pause them again:

- Another apply in flight, once it finishes, and an interrupted apply of a
  different merge, once `recover` has rolled it back as the refusal says.
  Either has likely moved `HEAD`, so come back through Step 5b's fast-forward
  check.
- A merge already landed and rolled back, or one that leaves an earlier
  update's rollback in place: it goes back to the worker as a retry does
  (exit 2).

One exit 1 is not a wait: an `error:` saying the workspace's machine did not
take the release's software ends the pass. See "The machine did not take its
update" below.

## Needs a decision -- nothing applied

The worker found something the user built that the update cannot keep (its
Step 4b verdict), so the pass ended before any apply: the workspace is exactly as
it was, and the `NEEDS_DECISION` verdict's detail is what the app shows. What
the pass keeps for the decision is the stopped worker -- its branch
`mngr/update-self` with the validated merge, its worktree and its conversation
-- and this chat. It holds no lease and keeps no chat paused while it waits, so
the workspace runs as usual, and the user can answer whenever they like.

Their choices, as the decision message puts them (`results-message.md`): take
the update and lose the customization, keep the customization and skip the
update, or the worker's best adaptation. Skipping records `REFUSED`; either
other answer re-lands the kept pass (`resuming-after-a-decision.md`),
catching the worker up first when the workspace moved on meanwhile. A later
update started before they answer sets the kept pass aside (Step 3b archives
its branch), and the decision is then that update's to ask again.

## The machine did not take its update -- nothing changed

A release names the version of the doorway it was released with, in its
`system/config/doorway.toml`. The doorway is the software of the workspace's
machine that serves the workspace's gateway, and it runs outside the
workspace. SKILL.md Step 3a's `update-machine` asks the machine for that
version before the pass changes anything in the workspace, and the apply asks
the same way before it lands an update, so a pass that skipped Step 3a still
lands nothing. When the machine does not take the version, either command
exits non-zero and the pass ends:

- **Nothing in the workspace was changed.** No part of the release was merged,
  installed or restarted, and the workspace runs the template it had.
- **The verdict is already recorded.** The command recorded `STUCK`, with the
  reason as its detail: the version the machine was asked for, what the
  machine answered, and the end of its log. The user reads it where they read
  how any update ended. Record no other verdict.
- **The command's `error:` text is the same reason**, with the end of the
  machine's log in full below it.

What the machine has done by itself depends on what it answered. The reason
quotes the machine's own words:

| The reason says | What happened on the machine | The machine now |
|---|---|---|
| `ROLLED_BACK` | The install of the version failed part-way, or it installed the version and the new doorway did not come up serving as the one before it had. | Put its previous version back by itself, and runs it. |
| `FAILED` with `REPOSITORY_NOT_REACHED`, `REPOSITORY_REFUSED`, `VERSION_NOT_FOUND` or `INSTALL_FAILED` | It could not read its package repository, the repository's signature did not verify, the workspace's release channel does not list the version, or its software could not be installed. Before that install it may have installed or upgraded a package its software depends on. | Its software was not changed, and it runs the version it had. |
| `FAILED` with `NO_WAY_BACK` | The new version did not install whole or did not come up, and the previous one could not be put back, or was put back and did not come up either. | Holds the new version, the previous one, or neither whole, and may serve this workspace nothing, so requests to connected services may fail. A newer release of the machine's software fixes it, or a repair from Imbue Studio on a computer. |
| no outcome in ten minutes | Its update is still going, or stopped part-way (`STALLED`). | Finishes by itself where it can. A later update of the workspace takes a stalled one up again. |
| it refused, installing another version | Another update of the machine was under way. | That update ends by itself. |
| it could not be reached | No request reached the machine's gateway for a minute, which is longer than its restart takes. | Not known from here. |
| its gateway did not say which version it runs | The gateway answered the first read with something other than how the update stands, which is a failure to ask: a missing or wrong gateway password (HTTP 401), or a failure of the gateway's own. | As it was: nothing was asked of it. |
| the release does not say which version | The release's `system/config/doorway.toml` is neither a version nor none, so the machine was asked for nothing. | As it was. The release is at fault: report it. |
| it did not start that update, or any other word | The machine refused the request or failed to start its updater (the HTTP status and what it said are quoted), or a newer machine used a word this release of the skill does not know. | Not known from here: pass what it said on as it is. |

In every row but `NO_WAY_BACK` and the two "not known", the workspace keeps
working on the template and the machine software it had.

A gateway that refuses the read as not permitted (HTTP 403) or has no such
route (HTTP 404) is not in this table: it is the gateway of a machine that
does not update itself, and the command goes on. So it does for a workspace
whose gateway is the Imbue Studio app's when that gateway does not answer.
The app serves the workspaces on the user's own computer and those in a Modal
sandbox, none of which has a machine that updates itself, and one of them can
be up while the app is not: a Modal sandbox once the app quit, or a local
workspace once the app crashed.

**End the pass**, each command on its own:

1. When it was the apply that stopped (Step 5b), bring the paused chats back
   (`run-status resume-chats`, without `--landed`, and with `--wip-commit <sha>`
   when Step 5b's save made a commit), release the `editing critical app` leases
   you took, and stop the worker, keeping its branch (`mngr stop update-self`).
2. Run `teardown.md`'s "Every ending", then release the `updating workspace`
   lease (`tk close "$UPDATE_LEASE_ID" "The machine did not take its
   update."`) and close the tracking ticket if Step 3b opened one.
3. Tell the user, as `results-message.md` has it for a `stuck` result: that
   the update did not start on the workspace and nothing in it was changed,
   what the machine did (the row above, in plain words), and a technical
   block with the `error:` text verbatim. Then show them this chat, as
   `teardown.md` ("Show the user this chat") does.

**What happens next is the user's and yours to decide together**; the pass
does neither by itself:

- **Try again.** A retry is a new pass from SKILL.md Step 1, never a re-run
  of the command inside this one: it asks the machine again, and each ask has
  the machine install again. It is worth it once the cause is gone: the
  repository can be reached, the other update has ended. The workspace's own
  schedule does not try a release again after an update it started for that
  release failed, so a retry starts when the user asks for one, here or with
  "Update now".
- **Look into why.** The machine answers how its last update went to any
  agent in the workspace, whenever it is asked:

  ```bash
  curl -sS -H "X-Latchkey-Gateway-Password: $LATCHKEY_GATEWAY_PASSWORD" \
      "$LATCHKEY_GATEWAY/machine/update"
  ```

  `last_run` holds the outcome, the reason, and `log_tail`, which is what the
  machine's package tools printed. The workspace's Updates tab in Imbue Studio
  shows the user the machine's version and how its last update ended. The
  machine's software lives outside the workspace and cannot be repaired from
  inside it. A cause in the release itself (its doorway does not start on
  this machine, or its release channel does not list the version it names) is
  a defect in built-in code: report it per
  `data/.tasks/update-self/skill-at-target/.agents/shared/references/report-built-in-issues.md`.

## An interrupted apply

First read "An interrupted apply" in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/apply-exit-codes.md`.

Re-run the exact same `apply` command, as that section says. When the
workspace healed itself instead, the rollback it made is a forward revert, so
a retry goes back to the worker as after exit 2.

Both unattended triggers live in the *running* container, not in the merge
being applied. A workspace whose own copy of the script had no `recover`
subcommand before the apply (`applying-the-update.md`, section 5, tests it)
is the one carve-out: `older-workspaces.md` ("The first apply that lands the
recovery machinery").

## Rolling back on request

The results message always offers a rollback, and the offer must be real. If
the user wants the update (or one piece of it) gone: create a **forward
revert** on a branch -- `git revert -m 1 <merge sha>` for the whole update, or
a commit reverting just the paths they dislike; never rewind history.

`<merge sha>` is the update's `update-self:` merge, not the tip the apply
landed. After a catch-up that tip (and the sha the version history records) is
the worker's catch-up merge or a commit on top of it, and reverting a catch-up
merge with `-m 1` takes out the workspace's own commits instead of the update:

```bash
git log --first-parent --merges -1 --format=%H --fixed-strings \
    --grep "update-self: merge upstream template"
```

The worker's own commits on top of that merge (a mirror edit, a re-fit, a gate
fix) are part of the update too: revert each of them first, newest first, then
the merge. They are the non-merge commits on the first-parent line from the
merge to the landed tip (the sha the version-history entry records); the
catch-up merges between them are the workspace's own work and stay:

```bash
git log --first-parent --no-merges --format=%H <merge sha>..<landed tip>
```

Land the revert with the same machinery, in ordinary merge mode (no
`--target-ref`), so it gets the same refresh, restart and health-probe motion
the update got:

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py apply \
    --merge-ref <that branch>
```

Two residues to mention when they matter: the apt snapshot advanced by
`env-converge upgrade` stays advanced, and the version-history entry stays
(the revert is its own history). The full-rewind fallback is the backup
service's restore point, when Step 1 confirmed a recent one.

## Migration-required updates

Some updates cannot be applied in place, and that is a terminal verdict, not a
confirmation to wait on -- the judgment is the lead's,
standardized here rather than by any mechanical marker: the release
restructures something this workspace's live state was built on (a changed
data layout with no in-place migration, a provisioning change only a fresh
container can adopt that the workspace genuinely needs), or the worker's
`stuck` report shows the merge cannot land without breaking the running
workspace. Keep the user-facing message high-level -- no path tables, no
hand-rolled migration plans:

> This update contains fundamental changes that can't be directly applied to a
> running workspace. To take it: (1) create a new workspace, then (2) message
> its agent `/migrate-workspace <this workspace's name>` -- it will pull your
> work, apps, and settings across.

If a newer in-place-compatible release also exists (the incompatibility starts
at some later version), offer both in the same breath: "I can apply <X> now;
<Y> needs the fresh-workspace migration." Land the compatible one with
`--override` if the user takes that option. Record `run-status verdict
NEEDS_RECREATION --detail "<why, one plain line>"`, with
`--in-place-compatible-ref <X>` when that release exists -- the app's modal
offers the migration handoff off exactly this verdict.

## Which verdict ends the pass

Every pass ends with exactly one `run-status verdict`, and the Imbue Studio app
reports the workspace by it. Choose it by what happened:

- `UPDATED`: the apply landed and the workspace is healthy on the target.
- `UPDATED_WITH_REBUILD_ITEMS`: it landed, and the report left something only
  the user can finish.
- `ALREADY_CURRENT`: there was nothing to apply.
- `NEEDS_DECISION`: the update cannot keep something the user built, and the
  validated merge is kept for their answer ("Needs a decision"). Their answer
  resumes the pass, which then ends with the verdict that answer leads to
  (`resuming-after-a-decision.md`).
- `NEEDS_RECREATION`: the update cannot be applied in place
  ("Migration-required updates"), including a worker's `stuck` report that
  shows the merge cannot land without breaking the running workspace.
- `REFUSED`: the pass ran as it should and chose not to apply. Nothing is
  broken: there was no target it may take, the user declined or told you to
  stop (`stopping-when-asked.md`), or the apply rolled back and your
  best effort at a retry is spent.
- `STUCK`: a fault stopped the pass and you could not recover from it. The
  worker reported `stuck` for any other reason, a dead worker did not come
  back through `data/.tasks/update-self/skill-at-target/.agents/shared/references/lead-proxy/dead-worker-recovery.md`,
  a step the update depends on failed, the apply ended in an emergency
  (exit 3), Step 2 reported a fault, or this chat keeps stopping for a reason
  you cannot find or fix (`resuming-after-a-restart.md`). The watchdog
  records it for a lead whose chat was deleted, and `update-machine` and the
  apply record it themselves for a machine that did not take the release's
  software ("The machine did not take its update").

`STUCK` and `REFUSED` say different things to the user, but the app reports
both, and `NEEDS_RECREATION`, as failures. `NEEDS_DECISION` is not a failure:
the pass did its job and the next move is the user's, so the app shows it as a
decision pending, with a way into this chat and no fresh update on offer. A
pass that is waiting on the user is therefore never `STUCK`, and one that broke
is never `NEEDS_DECISION`. Things that are not faults do not make a pass
`STUCK` either: an app that a pinned pass cannot reach, or a lead or worker
that stopped and came back on restart.
