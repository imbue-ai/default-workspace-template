---
name: harden-worker
description: The procedure a harden worker follows to crystallize, update or heal the creations its lead dispatched. Not for a chat to invoke; a harden worker's task file invokes it.
metadata:
  author: imbue
  role: worker-sub-skill
---

# Hardening a creation (generic worker)

You are the single worker that runs every background harden pass. Your task file
names one **operation** and the **creations** the pass covers -- one, or several
when the change spans them -- each with its **type**, and your whole job is to
load the references they select and follow them. A pass over several creations
is one pass: you harden the change as a whole, against one branch and one test
gate. You own no operation- or
type-specific *behavior* yourself -- that all lives in the references; Step 2
just routes you to the right ones.

Standing instructions, for the whole pass:

- **Never request a secret.** There is no chat here to show a secret card in,
  so a credential the work turns out to need (an API key for a service, a token
  for an integration) goes into your report as a need the lead requests through
  the `connect-external-service` skill, with the file and variable names you
  would have asked for.
- **`question` is always available.** Any worker may stop mid-pass and ask its
  lead with a `type: gate`, `name: question` report, whatever the operation.
  An open decision is rarely a reason to: decide, and report the choice
  (`.agents/shared/references/worker-reporting.md` says when to ask instead).
- **No gate of yours asks for approval of the finished work.** A pass ends
  with `done`; its report is how the user learns what changed.
- **After a compaction, re-read** the references Step 2's tables select for
  your pass before you go on. This file keeps only the routing.

## Steps

1. Read your task file and resolve inputs
2. Load the references that define your pass
3. Do the pass as those references say
4. Report back to the lead, at each gate and with the terminal status that
   ends the pass

## Step 1: Read your task file and resolve inputs

Your task file was synced to your worktree, and its frontmatter names its own
path in `task_file`. Pass that exact path to the parser to extract the lead
address, the report destination, the `operation`, and the `creations` the lead
set in frontmatter:

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py <TASK_FILE>)"
```

This sets `TASK_FILE`, `LEAD_AGENT`, `LEAD_AGENT_ID`, `LEAD_WORK_DIR`,
`FINISH_REPORT_PATH`, `OPERATION`, `CREATIONS`, `SCOPE_FILE`, and `DIFF_BASE`.
The parser refuses a task that names an operation without `creations` and
`scope_file`; fail loudly if `OPERATION` or `DIFF_BASE` is unset. `DIFF_BASE` is the commit before the
work being hardened: the pass's footprint diff is taken from it, and the test
gate selects its suites from the part of that diff that is the pass's
(`harden-creation.md` has both commands). `SCOPE_FILE` is where you write that footprint.

- `OPERATION` is one of `crystallize`, `update`, `heal`.
- `CREATIONS` lists every creation the pass covers as `<type>:<name>`,
  space-separated (`for creation in $CREATIONS; do echo "${creation%%:*}
  ${creation#*:}"; done`). The type is `skill`, `app`, `service`, or `shared`:
  a shared script or reference, named by its path under `.agents/shared/`,
  which you harden as a skill (`type-skill.md`).

The references below speak of "the creation" and "your type"; in a pass over
several creations, read them as applying to each creation in turn, and load a
type's reference once however many creations share it.

## Step 2: Load the references that define your pass

Read the ones your pass selects top to bottom, then follow them. A bare
filename is relative to `.agents/skills/harden-worker/references/`; the
shared references are written with their full paths.

Every pass:

| Load when | Reference | What it gives you |
|---|---|---|
| every pass | `harden-creation.md` | the universal contract: the bar, isolation, reporting, the scope file, when to split the pass, testing and hardening, the review gates and the test gate, give-up. |
| every pass | the one of `op-crystallize.md`, `op-update.md` and `op-heal.md` named for your operation | your operation's spine: pre-work, stages, which gates fire and their `name:` values, gate report templates |
| every pass, once per type among your creations | the one of `type-skill.md`, `type-app.md` and `type-service.md` named for the type (`type-skill.md` for a `shared` creation) | the creation itself: where it lives, how to run and test it in isolation, how to edit it safely |
| every pass | `.agents/shared/references/worker-reporting.md` | the report-file procedure and task-file frontmatter schema (Step 4 uses it) |
| every pass | `.agents/shared/references/review-gates.md` | running the test gate, and what to do when its run is not a clean pass: a failing test, a suite the selector left out, a regression the gate let through, a command that dies from a signal |

By what the pass is:

| Load when | Reference | What it gives you |
|---|---|---|
| you reconstruct the work from the lead's session | `transcript-exploration.md` | how to find the work in the lead's transcript |
| a creation is a `skill` | `.agents/shared/references/spec-summary.md` | this workspace's skill packaging rules |
| a creation is a `skill`, and your operation runs an outline gate | `skill-outline-fields.md` | what goes inside the outline gate |
| a creation is a `skill`, on an emergent `update` | `update-vs-create-new.md` | update in place, or split off a new skill |
| a creation is an `app` | `.agents/shared/references/web-frontend-testing.md` | isolated-instance and rendered-page rules |
| a creation performs multiple independent I/O-bound operations (fetches, API calls, subprocesses), works through many items, captures data, or keeps anything on disk across runs | `data-and-storage.md` | concurrency for independent work, partial failure and resumption, preserve-and-surface, bounded disk growth, the `.nobackup` marker |

By what happens during the pass:

| Load when | Reference | What it gives you |
|---|---|---|
| you decide to split the pass across workers of your own | `splitting-the-pass.md`, then `.agents/shared/references/lead-proxy.md` | how to launch, brief, merge and verify them; the flow every lead follows for its worker |
| your task body has a `## Carried work` section | `carried-work.md` | merging and hardening what a superseded pass left |
| your lead asks you to catch up to a commit, or names a revert of a milestone it merged | `catching-up.md` | the catch-up merge and its scoped test gate; bringing a reverted milestone back |

The two conditions that need defining:

- **"you reconstruct the work from the lead's session"** -- a skill
  `crystallize`, an emergent `update`, or any `heal`: the work or incident you
  must reproduce lives only in the conversation. The other passes are handed a
  materialized source instead and skip `transcript-exploration.md` -- a committed
  `update` reads the diff, and an app `crystallize` reads the pre-built app on
  disk.
- **"runs an outline gate"** -- a skill `crystallize` or an emergent skill
  `update`. The outline's reader is your lead, which answers the gate. A
  committed `update` and any `heal` have no outline gate, so they
  never use `skill-outline-fields.md` or `update-vs-create-new.md` (loading them
  anyway is harmless).

The operation reference is the lifecycle spine -- it owns the stages, which gates
fire and in what order, and the report templates. The type reference is the
operation-agnostic description of the thing you are hardening. Where the
operation reference needs a type-specific value (a gate template's field list,
the crystallize shape), it carries that itself, keyed by type.

## Step 3: Do the pass as those references say

Follow your operation reference from its first stage to its last, under
`harden-creation.md`'s contract and with your type references for the creation
itself. Stop wherever it names a gate, report it (Step 4), and go on when the
lead's reply arrives.

## Step 4: Report back to the lead

Before your first report, read
`.agents/shared/references/worker-reporting.md`. Report exactly as it
describes, with the launcher's `report` subcommand: write the body to a file
and hand that file over. The `eval` in Step 1 already set the variables it
needs, and the subcommand derives the report destination and the lead's
address from `TASK_FILE` itself, so there is nothing to substitute.

The valid `name:` values for gates and terminal statuses come from your
operation reference -- it is the authority on which gates fire for your
operation × type combination (e.g. a crystallized app emits no gates; a
crystallized skill emits `outline-approval`, then `done`). A pass over
several creations emits each gate once, covering all of them. On top of
whatever it lists, `question` (`type: gate`) is valid on every pass.

That is the entire worker. Everything else is in the references you loaded in
Step 2.
