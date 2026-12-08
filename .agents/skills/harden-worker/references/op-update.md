# Operation: update

The **change-an-existing-creation** operation: extend, refactor, or verify a
creation that already exists. Load this alongside `harden-creation.md` (the
universal contract) and your creation reference (where it lives, how to test it,
what not to touch).

The creation already exists on disk, so there is nothing to reconstruct. The one
axis of variation is a **design-gate toggle** keyed on whether the change is
already committed:

- **Committed** -- the lead and the user discussed the change live and it is
  already committed on the branch (you branched off it, so it is present in your
  worktree). The design was approved organically in chat, so **skip the design
  gate**; read the committed change as ground truth, verify it, and report
  `done`.
- **Emergent** -- a skill ran but additional *repeatable* work had to be done by
  hand, with no design conversation. **Run the design gate first**: reconstruct
  the incident from the lead's transcript, propose a design, and get it approved
  before implementing.

Neither path asks anyone to approve the finished work: you commit it and
report `done`.

Read the toggle from the task file's `## Change origin` marker (`ORIGIN:
committed` or `ORIGIN: emergent`). The marker is required -- fail loudly if
absent or unrecognized.

## Contents

- Valid report `name:` values
- Critical-app handoff
- Emergent path
- Committed path
- Both paths
- If no change is needed
- If you need to give up

## Valid report `name:` values

- Gates: `outline-approval` (emergent only -- the design gate), and `question`
  mid-flight in every shape, when
  `.agents/shared/references/worker-reporting.md`'s rule for one applies.
- Terminal statuses: `done`, `stuck`, `no-update-needed`.

## Critical-app handoff

When the task says it is the careful flow's handoff
for a critical app (the shell, the chat, the terminal, or a user app whose
manifest says `critical = true`; see `type-app.md`, "Critical apps"), there is
no `## Change origin` toggle and **no approval gate**. The user already
approved the shape in the lead's live editing loop, before you existed, and the
lead committed every round it showed them, so the branch you are checked out on
*already carries the approved change*. There is nothing for an approval gate to
ask; a mid-flight `question` is still valid when the answer is not in your task
file or the repo.

Read the task body for which of the two handoff shapes you were given:

- **Implement for real, then harden.** The branch carries an approved but
  deliberately rough edit. Turn it into the real implementation, keeping the shape
  the user approved, then harden it.
- **Harden only.** The branch already carries the real, user-approved change.
  Verify and harden it -- **do not re-implement it**, and do not redesign the
  approved shape.

Either way, verify each creation in the pass per its own type reference --
the apps per `type-app.md` and
`.agents/shared/references/web-frontend-testing.md` -- then report `done`
(or a mid-flight `question`, or `stuck`) with a body that tells the lead what
landed:

```
Hardened <every creation the pass covers> on branch `<branch>`.
- Change: <one-sentence>
- Frontend / backend: <which, and the files touched>
- Bundles built: <the static/ path of every bundle you built, all three when the shared library changed>
- Tests run: <the test gate's commands (select-tests) and Playwright -- all pass>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
- Screenshots reviewed: <pages/states you eyeballed>
```

The committed/emergent paths and gates below apply to every other skill, app,
and service task.

## Emergent path

### Stage 1: Replicate

1. Read the task file: the `## Incident summary` and the `## Anchors` verbatim
   quotes are your primary guide.
2. Read `.agents/skills/harden-worker/references/transcript-exploration.md`,
   then locate the incident and the manual follow-up in the lead's transcript
   as it says.
3. Read the creation's current state on disk per your creation reference.

### Stage 2: Design and the design gate

For a **skill** creation, first read
`.agents/skills/harden-worker/references/update-vs-create-new.md` and decide
by it between update-in-place and split-a-new-sibling (default to in-place;
only split when the gap has a concrete standalone use case). Other creations
update in place.

Propose one outline covering every creation in the pass. For a **skill**, read
`.agents/skills/harden-worker/references/skill-outline-fields.md`, which
defines the outline contents, before you write it; add the update decision
(update-in-place vs. new sibling). For an **app** (or a service), the
outline is the decision, what changes, and the routes/scenarios affected.

Your lead reads the outline and answers it, so write it for the lead:

- Say, in a line of its own, whether the design changes what the user sees or
  what the creation does. That line decides whether the lead takes the design
  to the user, so judge it from the user's side.
- Say plainly when it carries a cost or long-run estimate the user will incur.
- List your open questions, each with the answer you would pick.

Write a `type: gate`, `name: outline-approval` report with the outline plus
"Approve this outline? (yes / no with notes)". Deliver it and stop. Wait for an
explicit yes before coding.

### Stage 3: Implement

Edit the creation per your creation reference, preserving the existing contract
for current callers unless the outline calls for a breaking change. After the
localized edit, sweep the rest of the creation for any cross-reference,
summary, or description that names the changed material and update it too --
treat the sweep as part of the edit, not a follow-up.

## Committed path

### Stage 1: Read the committed change

1. Read the task file's `## Committed change` section: branch, commit range,
   summary, and design rationale.
2. Read the pushed `commit.diff` / `commit.log` (staged alongside the task file)
   to see the actual diff, and read the creation's post-change state on disk.
3. If the rationale alludes to conversational context the diff does not explain,
   locate those turns in the lead's transcript.

### Stage 2: Verify against the rationale

Cross-check the committed change against the stated design rationale: does the
diff implement what the rationale describes (fidelity)? Does the edited creation
stay coherent -- no orphaned references, broken links, or cross-reference drift
(consistency)? If the rationale claims backward compatibility, do existing
callers still work? Do not redesign. Where the diff and the rationale diverge,
decide which stands and name it on your `done` report's `Decisions made:` line,
or raise a `question` when `.agents/shared/references/worker-reporting.md`'s
rule for one applies.

## Both paths

### Validate and run scenarios

Validate the creation per your creation reference, then run 2-3 scenarios. At
least one must exercise the changed path (the absorbed incident in the emergent
path; the changed path in the committed path); others exercise neighbouring or
edge paths to catch regressions.

If the change introduces a new persisted store or enlarges an existing one --
newly fetching and storing data, adding a log/cache/archive, or widening what an
existing store retains -- read "Bound disk growth" in `data-and-storage.md` and
apply its contract to that store: give it an explicit retention bound, evict as
part of the run that writes, and cover the bound with a test. An update that
turns a stateless creation into one that accretes is exactly where an unbounded
store slips in, since the harden attention is otherwise on the changed path.

### Review gates

Ensure all review gates have been run per `harden-creation.md`, before your
`done` report, so it already reflects the verdicts.

### Commit and hand off

Commit on your branch and emit a `name: done` terminal report. There is no
approval to wait for: the lead applies the change and tells the user what is
different from the `User will notice:`, `Decisions made:` and `Retention:`
lines, which `.agents/shared/references/worker-reporting.md` ("Terminal status
report bodies") says how to write. The body is keyed to your creation:

**Skill:**

```
<Updated | Created> `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- SKILL.md: <one-line summary, or "unchanged">
- Scripts: <one-line summary per script, or "none -- pure prose skill">
- Scenarios run: <list, with pass/fail>
- Shape changes: <none, or the output-schema / field / CLI / exit-code deltas a
  consumer or surface would need to adapt to>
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
Updated app or service `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- Change: <one-sentence>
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

In the committed path a clean verification may produce no new worker commits
-- that is fine; say "Verified on branch" in place of "Committed on branch",
and the merge still brings the live commit forward.

## If no change is needed

If the right answer turns out to be "leave the creation alone", emit a
`name: no-update-needed` terminal report. Do not commit a null change.

## If you need to give up

Emit a `stuck` terminal report per `harden-creation.md`, stating what blocked
you and where the work stands.
