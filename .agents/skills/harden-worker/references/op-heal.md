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
- Terminal statuses: `done`, `stuck`.

## Critical-app exception

When the creation is a critical app (the shell, the
chat, the terminal, or an app whose manifest says so; see `type-app.md`,
"Critical apps"), your `done` is not applied as it stands: the user approves
the fix through the lead's live preview. Run Stages 1-5 as written,
then -- once the fix is implemented and verified per `type-app.md` -- report
`done` with a body that summarizes the work so the lead can frame the preview:

```
Fixed <app> on branch `<branch>`. Ready to preview.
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

## Stage 5: Review gates

Ensure all review gates have been run per `harden-creation.md`, before your
`done` report, so it already reflects the verdicts.

## Stage 6: Commit and hand off

Commit on your branch and emit a `name: done` terminal report. There is no
approval to wait for: the lead applies the fix and tells the user what changed
from the `User will notice:`, `Decisions made:` and `Retention:` lines, which
`.agents/shared/references/worker-reporting.md` ("Terminal status report
bodies") says how to write. The body is keyed to your creation:

**Skill:**

```
Fixed `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- Root cause: <one-sentence>
- Change: <one-sentence>
- Scenarios run: <list, all pass>
- User will notice: <nothing | look and wording only | each change to what it does or stores, marked "asked for" or "not asked for">
- Decisions made: <none, or each choice you made on the user's behalf, with the alternative>
- Retention: <none, or each new limit on a store: which store, and the bound>
- References registered: <none, or one path per line>
- Outside footprint: <none, or one path per line with why it changed>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
```

**App or service:**

```
Fixed app or service `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- Change: <one-sentence (root cause + fix)>
- Routes affected: <list>
- Scenarios / tests run: <list, all pass>
- User will notice: <nothing | look and wording only | each change to what it does or stores, marked "asked for" or "not asked for">
- Decisions made: <none, or each choice you made on the user's behalf, with the alternative>
- Retention: <none, or each new limit on a store: which store, and the bound>
- References registered: <none, or one path per line>
- Outside footprint: <none, or one path per line with why it changed>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
```

The `References registered` and `Outside footprint` lines come from the scope
file (`harden-creation.md`).

In a pass over several creations, write one block per creation, in the order
the task lists them; the lines about the pass as a whole (the scenarios and tests
run, `Outside footprint`, which the scope file judges against every creation at
once, `Undeclared couplings`, `Flaky tests`) may instead come once, after the
last block.

## If you cannot fix it

If the root cause is impossible for you to implement, or the right fix would
change the creation's contract in ways the user should decide on, emit a
`name: stuck` terminal report with a recommendation (e.g. escalate to an update,
or manual investigation).
