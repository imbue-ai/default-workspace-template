# Lead-side proxy flow: milestone reports

## Contents

- How a milestone reaches you
- Milestone reports: provisional merge
- A milestone that is a note
- Rolling back a provisional merge

## How a milestone reaches you

`await` returns **milestone** reports alongside gates and statuses: any file
under `<REPORTS_DIR>/milestones/` with no same-named entry in
`<REPORTS_DIR>/consumed/`. It prints the file like `report.md`, exits 0,
archives it under its own name in `consumed/` (the short sha in that name is
what keys a deferred merge, and what makes the worker's re-delivery of the same
file inert), and names both paths on stderr. `report.md` wins when both are
waiting; the milestone comes back on the next poll.

## Milestone reports: provisional merge

On `type: milestone` the worker is not asking for anything: it committed
something usable and carried on. The frontmatter pins the commit; the body says
what is usable, what `## Tested` covers at that commit, and what is
`## Still pending`.

**Default to merging** -- earlier use is the point. Do not merge when:

- the body says the creation is not yet runnable (a design-only milestone),
- one of the pre-merge checks below fails, or
- the user's more recent request is still in progress (the "do not interrupt
  more recent user work" rule applies -- handle the milestone once their
  request is finished).

Before merging, read `.agents/shared/references/lead-proxy.md` ("Before a
merge") and run its two checks, and any your skill adds to them, exactly as
for `done`. A milestone whose merge conflicts is never resolved by hand
and never sent back to its worker, whatever your skill: abort the merge and
leave the milestone unmerged, unless one of your skill's checks settles that
conflict with no choice of yours (regenerating a generated lockfile, where
your skill has that rule). Do not re-run a check `## Tested` names as passing
at this commit; you may run ones it does not name.

Merge the **pinned sha, never the branch tip** (the tip keeps moving):

```bash
git merge --no-ff <commit> -m "Provisional merge of <WORKER_NAME> at milestone <name>"
```

If the merge changed a `pyproject.toml` or `uv.lock` (a new skill's `python/`
project, a dependency added to a skill or an app), bring the venv up to date
before running anything from it; `uv run --no-sync` never installs:

```bash
git diff --quiet HEAD^1 HEAD -- '*pyproject.toml' uv.lock || uv sync --all-packages --frozen
```

Then the **provisional go-live**, the minimum needed to use the thing: a skill
is on disk at `.agents/skills/<name>/` and invocable (one with a `python/`
project only after `uv sync --all-packages --frozen`, which installs its package
and any dependency the merge added into the workspace venv); an app gets its
window refreshed (a service has no window: restart its programs, as your
skill's go-live says). You do that refresh -- never hand it to the user. Your skill's end-of-pass work (post-crystallize
migration, closing the ticket) still waits for `done`.

Tell the user in one line and in non-technical language what's been updated. The
report body you just read is written for you, not them -- say what they can now
do, never what was tested, found or fixed:
  "Added a reusable skill."
  "Created an MVP app, using it now while it continues to be improved."

Whether or not you merged, the file is already in `<REPORTS_DIR>/consumed/`
under its own name -- the `await` that printed it archived it, as with every
report -- and the sha stays in that name, so a deferred milestone can be merged
later from the archive. Re-arm the poll; the worker's gates and terminal status
are still coming.

## A milestone that is a note

Your skill may name milestones that are notes: a worker's departure from what
it was asked to build, a cost estimate it measured. Such a report pins a
commit like any other, but nothing in it is for merging. Read it, act on it
as your skill says, and re-arm the poll. It is the worker's news to you: write
the user nothing for it unless your skill says to.

## Rolling back a provisional merge

```bash
git revert -m 1 <provisional-merge-commit>
git rev-parse HEAD
```

A revert is a **rejection of that milestone**: message the worker with why, as a
de facto "no with notes" (the merge commit's subject names the worker and
milestone, so the target is easy to find), and hand it the revert, the commit
the second command printed:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
    --task-file <TASK_FILE> -m "<why the milestone was reverted, in the user's voice> I reverted it as <the revert commit>: bring it back on your branch per 'A milestone the lead reverted' in worker-reporting.md, then fix it."
```

The reverted commits remain ancestors of your `HEAD`, so a later merge from
that branch would **silently omit** them. The worker brings them back on its
own branch, as a revert of your revert, so they reach yours again only with
its next merged report, fixed. Never reinstate them on your branch yourself:
that puts the work the user rejected back in front of them.
