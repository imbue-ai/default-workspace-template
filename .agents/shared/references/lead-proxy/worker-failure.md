# Worker failure handling

When a sub-agent you launched via `launch-task` (or a derivative skill like
`crystallize-creation`, `update-creation`, `heal-creation`) finishes in a failed
state -- or finishes DONE but produced the wrong result -- do **not** silently
retry and do **not** try to fix the worker's output inline. The main-agent layer
is not where worker bugs get fixed.

## What counts as a failure

A worker that crashed (`STOPPED` with no `archived_at` label, or an empty one)
is recovered first, per
`.agents/shared/references/lead-proxy/dead-worker-recovery.md`. Its crash
counts as a failure below only once that recovery has not brought it back.

- Worker state is `STOPPED` without reaching a normal completion.
- Worker state is `DONE` but its final message says it gave up, could not
  diagnose, or could not produce a result.
- Worker's branch is missing, empty, or contains a commit that clearly does
  not implement what the task file asked for.
- The reply to one of the worker's gates asked for changes, and the worker
  stopped instead of iterating.
- The worker's delivered report -- at its `finish_report_path`, e.g.
  `data/.tasks/harden/<slug>/reports/report.md` for a harden worker -- has
  frontmatter `type: status, name: stuck`, or the 30m poll timeout tripped
  without any report arriving and the liveness diagnosis
  (`.agents/shared/references/lead-proxy/liveness.md`) finds the worker wedged, or
  dead with a recovery that did not bring it back. The first case is the
  worker explicitly giving up (the report body names a reason); the second
  means it stopped without following its contract.

## What to do

1. **Capture context** while it's still available. Use whatever tools your
   runtime exposes (e.g. `mngr transcript <agent>`, `mngr capture <agent>`)
   to save the worker's final messages and any visible error output into the
   main-agent transcript so the user can read them.
2. **Tell the user** in plain language: what was supposed to happen, what
   happened instead, and where the evidence lives (branch name, transcript
   command). Keep it short -- the user decides the next step.
3. **Stop the worker, keep its evidence.** Once the context is captured and
   the user told, stop the worker and any workers it launched:

   ```bash
   uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py stop --name <worker>
   ```

   Its branch, worktree, and transcript remain for inspection; only the
   processes go, and the `archived_at` label the stop leaves marks it as
   stopped on purpose (so nobody restarts it as a crash). A stopped failure
   is destroyed only when your skill says a later pass replaces it, or the
   user asks. When the user overrides the failure, `create_worker.py reply`
   brings it back
   (`.agents/shared/references/lead-proxy.md`, "Resuming after the user
   overrides a failure").
4. **Update any outstanding tickets** (e.g. `tk` lifecycle tickets) with a
   note describing the failure; do not close them -- leave them open so the
   user can resume.
5. **Move on**. Do not re-spawn the same worker with the same task file in
   the same turn. If you have a genuinely different approach the user
   hasn't seen, mention it and wait for the user to authorize the retry.

## When retrying is acceptable

Only if the failure was transient and unrelated to the worker's logic:

- `mngr create` itself returned an error (provisioning failed, not enough
  resources, etc.) -- retry the create, not the task.
- The worker hit a rate-limit or transient network error before doing any
  work -- the task file is still good, retry it verbatim.

If you aren't sure whether a failure was transient, surface it to the user
instead of guessing.

## Why

The main-agent layer has a narrow role: dispatch, observe, merge, report.
Deciding *why* a worker's script or SKILL.md misbehaved and applying a fix
is exactly the job of `heal-creation` / `update-creation` -- both of which expect
to run *after* the user has weighed in.
