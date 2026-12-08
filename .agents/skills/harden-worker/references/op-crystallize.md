# Operation: crystallize

The **create** operation. The creation is coming into existence for the first
time and you are putting in the thorough pass that makes it real. Load this
alongside `harden-creation.md` (the universal contract) and your creation
reference (where it lives, how to test it, what not to touch).

There are two shapes, selected by which creation you are crystallizing:

| Creation | Shape | Gates |
|---|---|---|
| skill | **Reconstruct** -- does not yet exist on disk; build it from the lead's transcript and/or a handed-off sample | outline gate (Stage 2) |
| app | **Pre-existing, confirmed-live** -- already on disk; the user signed off on its shape live | none |

- **Reconstruct**: you build the creation from scratch, so the outline gate
  applies.
- **Pre-existing, confirmed-live**: nothing is reconstructed and there
  is no outline gate; harden it and report `done`.

Neither shape asks anyone to approve the finished work: you commit it and
report `done`.

## Contents

- Valid report `name:` values
- Stage 1: Reconstruct (reconstruct shape only)
- Stage 2: Propose an outline, then the outline gate (reconstruct shape only)
- Stage 3: Build / harden the creation
- Stage 4: Scenarios
- Stage 5: Review gates
- Stage 6: Commit and hand off
- If you need to give up

## Valid report `name:` values

- Gate (reconstruct shape only): `outline-approval` (Stage 2).
- Gate, either shape: `question`, mid-flight, when
  `.agents/shared/references/worker-reporting.md`'s rule for one applies.
- Milestones: `type: milestone`, any slug you choose (see
  `.agents/shared/references/worker-reporting.md`); non-blocking -- you never
  stop your turn for one.
- Terminal statuses: `done`, `stuck`.

In the pre-existing/confirmed-live shape, emit no stage gates -- just
`question` if you need one -- and finish with `done` or `stuck`.

## Stage 1: Reconstruct (reconstruct shape only)

1. Read the task file. The `## What was done` description and the `## Anchors`
   verbatim quotes are your primary guide.
2. Read `.agents/skills/harden-worker/references/transcript-exploration.md`,
   then locate the work in the lead's transcript as it says.
3. Research the relevant APIs, libraries, and existing utilities you will need.
   Prefer reusing existing functions over reimplementing.
4. If anything is unclear, add your question to the list in your outline.

If your task frontmatter sets `source_artifacts_dir`, the calling skill has
pre-staged scripts and sample data at that path. Read those first so you reuse
working code instead of rebuilding from scratch. **You are not bound to the
sample's data shape** -- crystallization is exactly the moment to reconsider how
the task should be done, including improving the output shape, field names, or
structure. When your planned output differs from the handed-off sample, call
that out explicitly in the outline (Stage 2) and again in your `done` report
(Stage 6): the lead may have surfaces built on the old shape that need
reconciling.

## Stage 2: Propose an outline, then the outline gate (reconstruct shape only)

The reconstruct shape applies only to skills, so the outline is a skill
outline. Before you write it, read
`.agents/skills/harden-worker/references/skill-outline-fields.md`, which
defines its exact contents (name, description, inputs/outputs, the
step-by-step flow with each step tagged `[script]` / `[ai-script]` /
`[prose]`, subcommand structure, and the 2-3 scenarios you plan to
hand-craft). Include any edge cases you foresaw but chose not to handle, and
why.

Your lead reads the outline and answers it. It takes it to the user only for a
spend decision, so write it for the lead:

- Say plainly, in its first lines, when it carries a cost or long-run estimate
  the user will incur.
- List your open questions, each with the answer you would pick.

Write a `type: gate`, `name: outline-approval` report whose body is the outline
plus an explicit "Approve this outline? (yes / no with notes)" prompt. Deliver
it and stop. If the reply asks for changes, iterate and emit a fresh
`outline-approval` report. Do not proceed without an explicit yes.

## Stage 3: Build / harden the creation

Build (reconstruct shape) or harden in place (pre-existing shape) per your
creation reference's layout and validation steps. Apply the universal
testing and hardening contract from `harden-creation.md`, and the rules of
`data-and-storage.md` that apply to the creation.

**Pre-existing shape:** Once its own tests pass on your branch, commit, read
"Milestone reports (non-blocking)" in
`.agents/shared/references/worker-reporting.md`, and declare a **milestone**
as it says. Name it for what is true at that commit, and make its
`## Tested` section list exactly what you ran here and what you have not
(for an app, naming the phone and sharing checks among what you have not).
The lead may merge that commit and let the user start using the hardened
build while you work through the rest of the pass, so do not stop your turn:
deliver it and go straight on. For an app, the first work after it is the phone
and sharing checks (`type-app.md`, "Phone and sharing checks"), so the user
gets the hardened core first; then Stage 4.

**Reconstruct shape:** do not declare a milestone yet. Only an outline has
been approved. As an example, a skill whose scenarios have never run is not
worth putting in front of the user; the milestone comes at the end of Stage 4.

## Stage 4: Scenarios

Hand-craft and run scenarios that exercise the creation end-to-end (happy path
plus realistic edge cases). Your creation reference gives the scenario specifics
(for a skill, the scenario template and the fixture-based tests for any external
data parsing). Fix the creation when a scenario fails; fix the scenario when the
creation is right but the scenario was wrong.

**Reconstruct shape (skill):** once the scenarios pass and
`uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name> --no-exemptions` prints
`ok`, commit, read "Milestone reports (non-blocking)" in
`.agents/shared/references/worker-reporting.md`, and declare a **milestone**
as it says. Name it for what is true at that commit; its
`## Tested` section lists the scenarios you ran and their results, the
validation, and what you have not run (the review gates are still ahead). The
lead may merge that commit so the user can start using the skill while you run
the review gates, so do not stop your turn: deliver it and go straight on to
Stage 5. Declaring a further milestone later is at your
discretion.

## Stage 5: Review gates

Ensure all review gates have been run per `harden-creation.md`, before your
`done` report, so it already reflects the verdicts.

## Stage 6: Commit and hand off

Once tests and gates pass, commit on your branch and emit a `name: done`
terminal report. There is no approval to wait for: the lead applies your work
and tells the user what changed from the `User will notice:`, `Decisions
made:` and `Retention:` lines, which
`.agents/shared/references/worker-reporting.md` ("Terminal status report
bodies") says how to write. The footprint lines come from the scope file
(`harden-creation.md`).

In the **reconstruct shape** (skill), the body is:

```
<Built | Created> `<name>`. Committed on branch `<branch-name>`. Ready to merge.
- SKILL.md: <one-line summary, or "unchanged">
- Scripts: <one-line summary per script, or "none -- pure prose skill">
- Scenarios run: <list, with pass/fail>
- Shape changes from the sample: <none, or the output-schema / field / CLI /
  exit-code deltas a consumer or surface would need to adapt to>
- User will notice: <nothing | look and wording only | each change to what it does or stores, marked "asked for" or "not asked for">
- Decisions made: <none, or each choice you made on the user's behalf, with the alternative>
- Retention: <none, or each new limit on a store: which store, and the bound>
- References registered: <none, or one path per line>
- Outside footprint: <none, or one path per line with why it changed>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
```

In the **pre-existing/confirmed-live shape**, the user already confirmed the
shape live, and the lead reveals/refreshes after merge. The body is:

```
Committed on branch `<branch-name>`. Ready to merge.
- User will notice: <nothing | look and wording only | each change to what it does or stores, marked "asked for" or "not asked for">
- Decisions made: <none, or each choice you made on the user's behalf, with the alternative>
- Retention: <none, or each new limit on a store: which store, and the bound>
- References registered: <none, or one path per line>
- Outside footprint: <none, or one path per line with why it changed>
- Undeclared couplings: <none, or each built-in suite select-tests missed, and the path it observes>
- Flaky tests: <none, or each test that failed in the gate and passed when rerun alone>
- Phone: <what you fixed for a phone and what you could not, or "nothing needed">
- Sharing: <routes made owner-only; the access log, or "none, visitors can only read"; anything the review found but could not fix>
```

The `Phone:` and `Sharing:` lines are an app's; leave them out for any other
creation.

## If you need to give up

Emit a `stuck` terminal report per `harden-creation.md`. For the reconstruct
shape, valid reasons include: the work had no stable process across hypothetical
re-runs (each re-run would need entirely different steps, not just different
data), or a dependency you cannot resolve. "Too judgement-heavy to script" is
not a valid reason -- model judgement that is a fixed part of the flow is
scripted, not abandoned.
