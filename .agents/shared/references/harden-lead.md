# Leading a harden pass

The dispatch steps the three lifecycle skills share: `crystallize-creation`,
`update-creation` and `heal-creation`. Your skill is the checklist: it names
its operation, carries each command with its own names filled in, and says what
goes in the task body and which gates and terminal statuses to expect. This
file carries what is the same for all three, in the order a pass meets it.

Two other shared references sit beside it: `harden-contention.md` (one pass
per creation, the checks before a merge, catching a stale pass up) and
`lead-proxy.md` (polling, answering gates, acting on a terminal status).

## Contents

- Names and paths
- Single-flight check
- The tracking ticket
- The task file
- Launching the worker
- Polling and proxying
- Before a merge: records the user already has
- Merge, then go live by type
- Telling the user what changed
- Putting an applied pass back

## Names and paths

- `$CREATIONS` is every creation the pass covers, each as `<type>:<name>`,
  space-separated: `app:<registered name>`, `skill:<directory>`,
  `service:<package>`, or `shared:<path under .agents/shared>` for a shared
  script or reference (e.g. `skill:migrate-config`, or `app:roadmap
  skill:sync-roadmap` for an app and the skill that drives it).
- Each creation's **type** is `skill`, `app`, `service`, or `shared` (handled
  as a skill). The worker reads it from the task file's `creations` and loads
  the type reference that matches; you use it for that creation's go-live.
- `$SLUG` names the pass: the creation's own name when there is one, otherwise
  a short kebab-case name for the change or the failure (`roadmap-sync`).
  `crystallize-creation` calls it `$NAME`, since it is the new creation's name.

Everything else follows from the operation (`crystallize`, `update` or `heal`)
and the slug:

| What | Value |
|---|---|
| Worker name | `<operation>-$SLUG` |
| Worker branch | `mngr/<operation>-$SLUG` |
| Runtime dir | `data/.tasks/harden/<operation>-$SLUG/` |
| Task file | `task.md` in the runtime dir |
| Scope file | `scope.json` in the runtime dir; the worker writes it |
| Report the poll waits for | `reports/report.md` in the runtime dir |
| Reports dir | `reports/` in the runtime dir. `await` archives each report it prints under `reports/consumed/` (a milestone keeps its own file name there, so a deferred one can still be merged later), and milestones arrive under `reports/milestones/` |

These are the substitutions `lead-proxy.md` asks its caller for.

## Single-flight check

At most one harden pass per creation may be in flight, and an `update` and a
`heal` pass on the same creation count against each other. So before an update
or heal pass opens its ticket, run the pre-dispatch check in
`harden-contention.md` ("Before dispatch: one pass per creation
(single-flight)") for every creation in `$CREATIONS`, and act on what it
finds:

- **No pass in flight on any of them**: dispatch.
- **Your own pass is live on any of them**: do not dispatch a second one. Note
  your new commits on your own ticket, as that reference says: the catch-up
  your own merge-time freshness check forces covers them.
- **Another agent's pass is live on any of them**: leave the note that
  reference describes on their ticket and stop. The catch-up forced at their
  merge time covers your change, so your turn-end obligation is met.
- **A pass's holder is gone but its worker is not**: take it over as its lead,
  as that reference says, instead of dispatching.
- **That reference had you supersede the passes that were in flight**:
  dispatch.

A crystallize pass does not run this check.

## The tracking ticket

One ticket tracks the pass from dispatch to go-live. Create the runtime dir,
create the ticket and start it, with your skill's command, before you write the
task file. For an update or heal pass two of its fields are read by other
chats:

- The **title** lists the creations (`<operation> $CREATIONS`), which is what
  the single-flight check matches on.
- The **description** names the worker (`Worker: <worker name>`), which is what
  that check's lookup of the pass's holder and worker needs.

Keep the ticket's id: your skill's last step closes it, once every creation in
the pass is live, not when the worker reports. A pass that ends with nothing
to merge (`no-update-needed`) closes it after destroying the worker, and a
`stuck` pass leaves it open.

## The task file

The task file is the worker's whole brief. Its frontmatter carries the same
fields for every operation:

| Field | What it is |
|---|---|
| `finish_report_path` | The report the poll waits for. The worker delivers every gate and status report there. |
| `scope_file` | Where the worker writes the pass's computed footprint at the start of its pass. You name the path; the worker creates the file. |
| `diff_base` | The commit before the work being hardened. The scope file's diff is taken from it, and the worker's test gate selects its suites from what changed since it. Your skill says which commit that is for its operation. |
| `operation` | `crystallize`, `update` or `heal`. |
| `creations` | `$CREATIONS`. |

`launch` stamps the rest into the file (your agent id, your checkout, the task
file's own path, the worker's agent id), so you write none of it.

The body is your skill's template, filled in:

- Describe the work, the change or the failure so that it makes sense to
  someone who has not seen your transcript, and state the contract the creation
  must honor afterwards.
- **Anchor the worker's search with verbatim quotes** wherever it has to find
  something in your transcript: the user's request, the failing command or
  error, a tool output that defined the recipe. Without anchors the worker
  scans the wrong region of your transcript.
- Tell the worker to invoke the `harden-worker` skill.
- Fill in the real content; do not leave a placeholder.
- **A crystallize pass on an app** carries, under a heading `## Requirements
  that changed after the build started`, each `change` recorded in
  `data/.state/hardening/app/<package>.changed-requirements.json` (`<package>`
  is the app's name with underscores for hyphens), or "none" when that file
  does not exist. The worker decides the app's structure from them.

## Launching the worker

**Commit any pending changes before you launch, and never harden inline.** The
worker is created from your committed HEAD, so uncommitted changes never reach
it -- and `create_worker.py launch` refuses a dirty tree outright. Commit your
work first (the change being hardened is exactly what belongs on the branch);
**commit, never stash** -- stashed work gets lost during multi-agent
coordination. A dirty tree (even unrelated changes) is never a reason to do the
hardening inline: commit, then dispatch. Hardening always runs in the background
worker. That includes files the user left unsaved: commit them unchanged, in a
commit of their own, which keeps them exactly as they are. Never hide a change
from git (an excludes file, injected git config) to get past the launcher's or
`select-tests`' refusal.

`launch` copies the runtime dir to the worker and sends it the task file. If
the frontmatter sets `source_artifacts_dir`, it copies that directory too, with
no extra flag.

## Polling and proxying

`lead-proxy.md` has the flow for every report. This section has what it leaves
to a harden lead:

- **The names it asks for** are in "Names and paths" above: the worker, its
  branch and the reports dir.
- **You own the poll for as long as the worker runs**, even if you reached
  your skill from another one and moved on to other work: without it, a
  question the worker asks is never answered and its finished work is never
  applied. Re-arm it after every gate and every milestone. End your turn once
  it is armed, unless work that is already yours remains: later steps of a
  skill that invoked yours, or something else the user asked for.
- **A worker stopped on `stuck` stays** until the user overrides the failure,
  which resumes it, or a later pass over the same creations supersedes this
  one (`.agents/shared/references/harden-contention/supersede.md`).

## Before a merge: records the user already has

Before any merge from the worker's branch, a milestone's included, after the
checks in `harden-contention.md` ("Before merge: lease, freshness,
conflicts"), read two lines of the report:

- **`Retention:` names a limit**: look at that store as it is now. The merge
  is held when applying the limit would remove records the store holds.
- **`Removes existing records:` names anything**: the merge is held.

For a held merge, ask the user first, in one line saying what would go, and
merge only on their yes. On a no, send the worker their answer with
`create_worker.py reply` and re-arm the poll: it changes its work and reports
again.

## Merge, then go live by type

Merge the worker's branch and destroy the worker as `lead-proxy.md` says for
`done` ("Terminal status: act and stop polling"), which also has the
venv sync a merge that changed a `pyproject.toml` or `uv.lock` needs. Then go
live for each creation in the pass, by its type:

- **skill** or **shared**: nothing beyond the merge (the worker's
  cross-reference sweep is part of the change), except `uv sync --all-packages
  --frozen` when it has a `python/` project, so the workspace venv carries its
  package and any dependency the merge added. If it is a built-in skill, the
  change is local drift to reconcile later via `update-self` (pull) or
  `submit-upstream-changes` (push).
- **app**: refresh its window, so the user sees the merged build:

  ```bash
  uv run --no-sync workspace-layout refresh --app <app-name>
  ```

  For an app `build-app` made, run this instead, which reloads its mock frame
  while one is up and its own windows otherwise:

  ```bash
  uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py refresh --app <app-name>
  ```

  Once a pass whose task carried the app's changed requirements is live,
  delete `data/.state/hardening/app/<package>.changed-requirements.json`: the
  pass has taken them into account.
- **service**: it has no window, so restart its programs (`supervisorctl
  restart <program>`): the one named after the package (`host_backup` runs as
  `host-backup`) and any `<program>-<role>` ones. `oom_priority`'s programs are
  named otherwise (`earlyoom`, `publish_cgroup_meminfo`, `resource_sampler`,
  and the `oom-tag-backstop` event listener): restart the ones the change
  reaches. A service with no program of its own (the Caretaker's check, which a
  routine runs) has nothing to restart: its next run reads the merged code.

Then record what the pass covered, straight after the merge and before any
other commit, with your skill's operation:

```bash
uv run --no-sync app-manifest mark-hardened $CREATIONS --operation <operation>
```

It writes a marker for each creation under `data/.state/hardening/` naming
your `HEAD` (nothing to commit): these creations count as hardened until one
of them changes again, and `uv run --no-sync app-manifest harden-status` lists
the ones that have. A shared script or reference keeps no marker and is
skipped.

If this pass superseded another and its task body named branches under
`## Carried work`, delete each one now that your branch holds its commits, as
step 5 of `.agents/shared/references/harden-contention/supersede.md` says.

Once every creation in the pass is live, tell the user what changed, as the
next section says.

## Telling the user what changed

A finished pass is applied without the user approving it. Tell them in one
line what they can now do, in their terms (`user-facing-language.md`), and
never ask them to approve it. What else the line carries comes from the
`done` body's `User will notice:` and `Decisions made:` lines:

- **`User will notice:` names a change**: say what is different, and end the
  line with an offer to put it back ("I can put any of that back").
- **A change marked "not asked for"**: name it as one they did not ask for.
  The offer to put it back covers it too.
- **`Decisions made:` lists a choice the user would notice** (in what the
  thing shows or does for them, or in what it keeps): name each such choice
  and the alternative on offer, in the user's terms. A summary such as "it is
  tested now" does not carry them. Never offer an alternative that would
  delete records the user has nowhere else.
- **A choice that changes only how the thing works inside** (how a log is
  trimmed, how long a lookup is cached): leave it out. The user can ask.
- **`User will notice: nothing`, and no choice they would notice**: say only
  that the thing is now tested and sturdier, with no offer to put anything
  back. Several such creations share that one clause.

Say nothing of how the pass found, fixed or checked anything, or of what you
left alone. A choice the worker left for the user to make goes first, as a
question, before what changed.

> Your roadmap sync is tested now and keeps working when Linear is slow.
> Nothing else about it changed.

> The digest is something I can re-run now. It skips emails with no text,
> which you didn't ask for, and keeps the last 90 days of digests. I can put
> either back the way it was.

> Your hours report is tested now. I had it start each week on Monday; say if
> you'd rather it start on Sunday.

## Putting an applied pass back

When the user wants a pass you applied put back, revert its merge, then go
live by type again so that what runs is what is on disk:

```bash
git revert -m 1 <MERGE_COMMIT>
```

A pass you merged in parts (a milestone, then `done`) has one merge commit per
part: revert them newest first. Bring the venv up to date as after the merge
when a revert changed a `pyproject.toml` or `uv.lock`.

The revert puts back the code, not the user's stored data. If the pass already
changed or removed records, say what stays as it is now.

If later work built on the pass and a revert conflicts, `git revert --abort`.
Tell the user it cannot be put back cleanly because later changes rely on it,
and offer to change the part they do not want instead.
