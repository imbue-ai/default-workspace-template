# Checking the creations a migration brought over

A migration moves everything a user built from a workspace on an older
template into this one, which runs a newer release. That is the move an update
makes, so the migration's worker runs an update's checks over what it brought,
as this skill's worker runs them over a workspace's own creations. A migration
owes them more than an update does: everything the user built moves at once,
and none of it has run here yet.

You are not updating and not a lead: there is no merge, no apply, and no
verdict. Run Step 4 of [worker.md](worker.md) with the migration's inputs in
place of an update's, and give what you found back to the migration, which
reports it its own way. Read this skill's files from this checkout: it is
already at the target, so nothing is staged.

- Inputs
- What stands in for what
- What runs
- What you hand back

## Inputs

The migration gives you a scratch directory (`CHECKS_DIR`) holding
`inputs.env`, with three values:

- `TARGET_REF`: the release this workspace runs.
- `SOURCE_REF`: the release the old workspace's template was at. Empty when
  the old workspace predates release tags. Then nothing that compares the two
  releases can run: the update range and what reads it (the creations' update
  footprints, customization survival), the retired names and the "what's new"
  digest. Report each as not run, with that reason, and run the rest.
- `BRANCH_POINT`: this workspace before the migration's first commit.

Each bash call is a fresh shell, so start every block that uses them with
`. "$CHECKS_DIR/inputs.env"`, having set `CHECKS_DIR` first. Make sure both
releases are present before Step 4, as [worker.md](worker.md)'s Step 1 does:
add the `upstream` remote from `system/config/parent.toml` when it is missing,
complete a shallow clone's history, and fetch the tags. An empty
`TARGET_REF` was resolved before the tags were here: resolve it again (`git
describe --tags --abbrev=0 --match 'minds-v*' HEAD`) and write it into
`inputs.env`. Still empty, it is a question for the migration.

## What stands in for what

Read every command and rule of Step 4, and of the `worker/` files it names,
with these in place:

| Step 4 says | For a migration |
|---|---|
| `data/.tasks/update-self/skill-at-target/<path>` | `<path>` |
| `data/.tasks/update-self/` (the pass's scratch) | `$CHECKS_DIR/` |
| the `parse_task_frontmatter.py` line, and `$TARGET_REF` | `TARGET_REF` |
| `$BASE`, `base.txt` | `SOURCE_REF` |
| the merge commit, and `HEAD^1`, the workspace before it | `HEAD`, and `BRANCH_POINT` |
| the merged set | every path `git diff --name-only "$BRANCH_POINT" HEAD` lists |
| `footprint-ranges`' local range, and its update range | `BRANCH_POINT..HEAD`, and `SOURCE_REF..TARGET_REF` |
| `has_local_footprint`, `has_merge_work` | both true |
| the lead's `data/.state/cron.d` | this workspace's routines, which the migration wrote |
| a `question` gate, or a hold that goes to the user | a question you hand to the migration |
| your in-branch edits | your commits from here on: the fixes these checks lead to |

## What runs

- **Step 4a, the impact analysis, in full**
  ([worker/impact-analysis.md](worker/impact-analysis.md)). Its retired
  names are what the template removed or renamed between the two releases,
  searched for across the migrated creations; its dependents are the
  creations that use what the template changed between them.
- **Step 4b, every item whose condition holds**, read with the table above.
  Every migrated creation is the workspace's own content, so the suites, lint
  and ratchets run over all of it (`select-tests --diff-base
  "$BRANCH_POINT"`), and each migrated app and service gets its isolated boot
  on a scratch copy of its data. "The workspace's apps"
  ([worker/validation.md](worker/validation.md)) gives every migrated app its
  record: one without a record is converted, and one that came with a record
  is regenerated. An app you cannot convert is a question for the migration.
- **Step 4c, the review gates**, scoped as an update's are, to every file
  that differs from `TARGET_REF`. A migration never takes the clean-pull
  skip.
- **Step 5's "what's new"**, so the user hears what the move to this release
  brought: `changelog-entries --base "$SOURCE_REF" --target "$TARGET_REF"
  --out "$CHECKS_DIR/whats-new.md"`.

Steps 1 to 3 (the inputs stand in for them, and there is no merge), 4d (every
agent of a migrated workspace is new, or recreated dormant) and 6 to 8 do not
apply.

## What you hand back

Commit each fix the checks lead to on the migration's branch. Give the
migration the sections of an update's report for what you did
([worker/report.md](worker/report.md)): Impact analysis, Validation, App
follow-ups, Customization survival and the review gates, with the same
evidence, plus the path of the "what's new" digest. Name each line of an old
program file a conversion dropped in the user's terms ("Apartment Hunt was
switched off; it now runs while its window is open").
