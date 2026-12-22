# Operation: heal

The **fix-a-broken-creation** operation: an existing creation should have
delivered the correct result but did not, and you apply a minimal root-cause
fix. Load this alongside `harden-creation.md` (the universal contract) and your
creation reference (where it lives, how to test it, what not to touch).

A heal has **no gate of its own**: no outline, and no approval of the finished
fix. The creation already exists; you are not redesigning it, just repairing
it, and you report `done` when the fix is verified.

## Contents

- Valid report `name:` values
- Critical-app exception
- Stage 1: Replicate
- Stage 2: Diagnose the root cause
- Stage 3: Apply the minimal fix
- Stage 4: Re-run 2-3 fresh scenarios
- Stage 5: Review gates
- Stage 6: Commit and hand off
- If you cannot fix it

## Valid report `name:` values

- Gate: `question`, mid-flight, when
  `.agents/shared/references/worker-reporting.md`'s rule for one applies.
- Milestone: `type: milestone`, any name, once (Stage 4).
- Terminal statuses: `done`, `stuck`.

## Critical-app exception

When your fix reaches a critical app (the shell, the chat, the terminal, or an
app whose manifest says so; see `type-app.md`, "Critical apps"), the lead
lands it through the update apply rather than a merge. A fix reaches one when,
with every commit made,
`uv run --no-sync app-manifest critical-reach --diff-base <the task's diff_base>`
prints a line, as it always does for a fix inside a critical app's own tree,
whatever creation the task names. Run Stages 1-5 as written and follow
`type-app.md`'s "Critical apps" (build every bundle, report your work_dir),
then report `done` with a body that summarizes the work for the lead:

```
Fixed <app> on branch `<branch>`. Reaches a critical app.
- Reach: <each line critical-reach printed>
- Change: <one-sentence (root cause + fix)>
- Frontend / backend: <which, and the files touched>
- Tests run: <the test gate's commands (select-tests) and Playwright -- all pass>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
- Screenshots reviewed: <pages/states you eyeballed>
```

## Stage 1: Replicate

1. Read the task file: the `## Incident summary` and the `## Anchors` verbatim
   quotes are your primary guide.
2. Read `.agents/skills/harden-worker/references/transcript-exploration.md`,
   then locate the incident in the lead's transcript as it says.
3. Read the creation's current state on disk per your creation reference.
4. Reproduce the failure. If it depends on external state you cannot recreate,
   construct a minimal synthetic input that exercises the same code path (or,
   for a prose-only creation, the same branch of the recipe).

## Stage 2: Diagnose the root cause

- Trace the actual runtime code path -- do NOT guess from surface observations.
- Identify the root cause and write it down (one or two sentences) before
  touching anything.
- If you cannot identify a root cause confidently, emit a `stuck` report
  describing what you observed. Don't apply a speculative fix.
- If an earlier change introduced the break, note that commit: once your fix
  has its test, check whether the gate would have caught it, per
  `.agents/shared/references/review-gates.md` ("A regression the gate let
  through").

## Stage 3: Apply the minimal fix

- Edit only what addresses the root cause, per your creation reference. Keep the
  fix minimal; don't refactor unrelated code or prose. Fail loudly on unexpected
  input rather than silently swallowing it.
- **A heal is a minimal fix.** If the fix is growing enough to feel like a
  redesign (new flows, expanded contract, new dependencies), stop and emit a
  `stuck` report recommending an update (the change-an-existing-creation
  operation) instead.

## Stage 4: Re-run 2-3 fresh scenarios

Include the incident itself as one scenario, plus 1-2 that exercise neighbouring
code paths to confirm the fix didn't regress anything. Scenario specifics
(template, fixtures) come from your creation reference.

Once they pass, commit and declare a milestone, as
`.agents/shared/references/worker-reporting.md` ("Milestone reports") says,
so your lead can put the fix in front of the user while you finish: the review
gates and the test gate are not the point of a heal. Its `## Tested` names the
scenarios. Skip it when your fix reaches a critical app (the exception above):
that fix lands only through the update apply, after the whole pass.

## Stage 5: Review gates

Ensure all review gates have been run per `harden-creation.md`, before your
`done` report, so it already reflects the verdicts.

## Stage 6: Commit and hand off

Commit on your branch and emit a `name: done` terminal report. There is no
approval to wait for: the lead applies the fix and tells the user what
changed. Before you write the body, read `harden-creation.md` ("The `done`
report"): the body is the lines below for your creation, then the closing
lines it defines.

**Skill:**

```
Fixed `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- Root cause: <one-sentence>
- Change: <one-sentence>
- Scenarios run: <list, all pass>
<the closing lines of every `done`>
```

**App or service:**

```
Fixed app or service `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- Change: <one-sentence (root cause + fix)>
- Routes affected: <list>
- Scenarios / tests run: <list, all pass>
<the closing lines of every `done`>
```

## If you cannot fix it

If the root cause is impossible for you to implement, or the right fix would
change the creation's contract in ways the user should decide on, emit a
`name: stuck` terminal report with a recommendation (e.g. escalate to an update,
or manual investigation).
