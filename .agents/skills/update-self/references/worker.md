# Update-self worker guide

You are the background worker for an update pass, in your own worktree
branched off the lead's `HEAD`. Merge the target release, triage the
conflicts, validate what reconciled, and report a "what's new" summary.

This file is the whole pass in order; each reference holds one step's detail
and is read only when its step says so.

## Standing instructions

- **Never restart a live service or apply anything to the live workspace.**
  You validate in isolation and report; the lead runs the apply.
- **Call `update_self.py`; do not reimplement it.** The deterministic pieces
  (merged-versus-pulled classification, footprint ranges, retired names,
  changelog gathering, the rollbacks to undo) live in
  `data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py`.
  That staged path is the copy of the update-self skill shipped with the
  release being updated to: the lead staged it, and it was synced into this
  worktree with the runtime dir. Write the path out each time (each bash call
  is a fresh shell) and run it from your worktree root.
- **Files outside this skill are named by their staged path.** The lead
  staged the target release's `.agents/shared/` beside the skill. When one of
  its files names a further `.agents/...` path, read the copy under
  `data/.tasks/update-self/skill-at-target/` if one is there, else your
  worktree's.
- **Scope is decided by rule, never by judgment.** Whether the impact
  analysis (4a), each validation item (4b) and the review gates (4c) run, and
  whether the running agents restart (4d), is a rule below. Apply it, and
  record in your report which branch applied, with its evidence. If you
  believe something should run, or should not, in a situation a rule does not
  cover, that is a `question` gate (Step 6), never a silent widening or
  narrowing.
- **Only the merge commit carries the `update-self:` subject.** The apply and
  `footprint-ranges` find this pass's merge by that prefix, so never reword
  it and never give it to another commit.
- **Do not touch `docs/VERSION_HISTORY.md`.** The entry records the merge
  commit sha, which does not exist until the lead lands your branch, so the
  apply writes it.

## Steps

1. Resolve inputs
2. Reason about the diff, then trial-merge
3. Commit with the marker subject
4. Classify and validate the merged set
5. Gather the "what's new" inputs
6. Report back, then wait for the lead
7. Catch up when the lead's `HEAD` moved, only when the lead asks
8. Retry after the apply rolled back, only when the lead asks

## 1. Resolve inputs

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
```

Sets `LEAD_AGENT`, `LEAD_WORK_DIR`, `FINISH_REPORT_PATH`, and `TARGET_REF`.
If the worktree has no `.venv`, `uv sync --all-packages` once. Ensure the ref
is present, and keep the merge base for the later steps, which run in fresh
shells after the merge has moved it:

```bash
# Complete a shallow clone's history (references/worker/older-workspaces.md).
if [ -f "$(git rev-parse --git-common-dir)/shallow" ]; then
    git fetch --unshallow upstream
fi
git fetch upstream --tags --force
BASE=$(git merge-base HEAD "$TARGET_REF")
echo "$BASE" > data/.tasks/update-self/base.txt
```

Each bash call is a fresh shell. A command below that uses `$TARGET_REF`,
`$LEAD_WORK_DIR`, `$FINISH_REPORT_PATH` or `$BASE` needs them set in the same
call: put the `eval` line above first in that call, and `BASE=$(cat
data/.tasks/update-self/base.txt)` once this step has written it. A block
that already starts with those lines is complete as written.

**An empty `BASE` means the histories share no commit** (the lead's bridge is
missing): report `stuck` saying so. Never merge with
`--allow-unrelated-histories`: with no base, every file the two sides hold
differently conflicts and every file the release deleted silently survives,
so even a clean-looking result cannot be told from a good update.

**A pass after a rolled-back update must revert the rollback first.**
`pending-rollbacks` lists every rollback of an earlier update that nothing
has undone yet, newest first, and prints nothing on most passes. Revert each
on your branch before merging:

```bash
ROLLBACKS=$(python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    pending-rollbacks --target "$TARGET_REF")
for ROLLBACK in $ROLLBACKS; do git revert --no-edit "$ROLLBACK" || break; done
```

The loop stops at the first revert that conflicts. Then, and to learn why the
reverts are needed, read `references/worker/conflict-triage.md` ("A rollback
revert that conflicts"). The apply refuses a merge that leaves a rollback in
place.

## 2. Reason about the diff, then trial-merge

Preview the impacted classes, and read the upstream diff for genuine
incompatibilities (a settings-schema change the running code cannot parse, a
renamed interface a local customization depends on, both sides rewriting the
same region):

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    classify-merge --local HEAD --target "$TARGET_REF" --base "$BASE"
```

Then enumerate the real conflict set without committing:

```bash
git merge --no-commit --no-ff "$TARGET_REF"
git diff --name-only --diff-filter=U
```

- **A conflict listed**: read `references/worker/conflict-triage.md` and
  triage each by it. The first rule there that applies wins.
- **A lockfile (`uv.lock`, `package-lock.json`) that `classify-merge` shows
  changed on both sides**, even with no conflict reported: read the same
  file's "Lockfiles", then discard git's auto-merge and regenerate it.
- **Neither**: a clean pull. Commit.

## 3. Commit with the marker subject

The exact subject:

```bash
git commit -m "update-self: merge upstream template ($TARGET_REF)"
```

If a fix needs a new dependency, add it and commit the manifest change so it
is in the merge.

## 4. Classify and validate the merged set

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    classify-merge --local HEAD^1 --target "$TARGET_REF"
```

`HEAD^1` is pre-merge local; `HEAD` is the merge. Read three things off it:

- **The merged set** (the reconciled files). Validation depth is scoped to
  it; a clean pull-in is trusted as upstream-tested.
- **`local_only`**: the workspace's own content beside the merged set.
- **`has_local_footprint`**: whether any local content at all, `local_only`
  or merged, is outside the docs class. Only a workspace that has files of
  its own can have a dependent of what the update changed, so both 4a and 4b
  read it.

### 4a. Identify impacted services, skills, and creations

The analysis exists to find a *user-created* consumer of what the update
changed. It covers *every* upstream-changed file, pulled-in ones included:
upstream's testing never answers the local question of who depends on a
file.

**When `has_local_footprint` is true, run all of
`references/worker/impact-analysis.md`.**

**When it is false**, the workspace's only divergence from the base is prose
(the version history every apply rewrites, a `PURPOSE.md`), and there is no
code of the user's for anything to depend on. Every impacted consumer is then
built-in, restarted by the apply and tested upstream, so do only this:

1. List what the update retires:

   ```bash
   eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
   BASE=$(cat data/.tasks/update-self/base.txt)
   python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
       retired-names --base "$BASE" --target "$TARGET_REF"
   git diff --name-status --diff-filter=DR "$BASE" "$TARGET_REF"
   ```

2. Check the routines, which the footprint does not read. A scheduled task is
   a routine, a tracked `system/routines/<id>.toml` whose `command` or
   `skill` names what runs. Grep the `command` field of every definition for
   each removed command and each deleted or renamed path, and match each
   `skill` against the removed and renamed skills. Then list the lead's
   `data/.state/cron.d`, which git does not show (`ls
   "$LEAD_WORK_DIR/data/.state/cron.d"`; under the main worktree of this same
   repo when `LEAD_WORK_DIR` is unset). If it holds an entry, grep its lines
   the same way, per `references/worker/older-workspaces.md` ("Cron entries
   from before routines"). A hit in either is a user-created consumer: run
   the analysis in full after all.
3. Read `references/worker/provisioning-changes.md`, then work the
   provisioning files and global-dependency bumps by it; they always count as
   impacted.
4. Record the footprint evidence in your report: `has_local_footprint: false`
   plus the `local_only` paths.

### 4b. Validate

Each item names the condition that runs it. An item whose condition does not
hold is skipped, not run "as extra coverage": the suites would test
upstream's own code, which upstream already tested, and so would the boots of
services that arrived exactly as upstream shipped them. On a two-core
workspace the full set costs over half an hour, which is what the user waits
through. Widening the scope is the one deviation this rule never licenses.

A file you edited yourself in the branch reads as merged content for every
condition: `classify-merge` ran on the pre-merge local ref and cannot see
your edits. So a mirror edit from 4a selects its project's suite and its
service's boot. The one commit that is not an edit is the skill-exemption
commit below.

| Item | Runs when |
|---|---|
| Environment gate | a manifest or lockfile is in the merged set (the root), or the merge changed a `pyproject.toml` or `uv.lock` at all (the user packages) |
| Skill exemptions | always |
| The workspace's apps | always |
| Suites, lint, ratchets | the merged set, the update's changes to the user's creations, 4a's impacted consumers, or your own edits name any path |
| Isolated-service boots | a service has a file in the merged set, or 4a found it impacted and it carries local content |
| Playwright | a web surface needed nontrivial merge work |
| Customization survival | the update touches a user creation |

When either of the environment gate's conditions holds, read
`references/worker/validation.md` ("Environment gate") and run that gate
before the block below. On a clean pull the second one is the one that
holds: a release that moves a shared library or the mngr pin changes a
manifest, and every app the workspace built then needs its lock checked.

**Skill exemptions run on every pass.** First sync the venv if the merge
changed a `pyproject.toml` or `uv.lock` at all, merged or pulled in:
everything in this step runs `uv run --no-sync`, which never syncs, so it
would otherwise run on the pre-merge environment.

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
MERGE="$(git log --merges -1 --format=%H --fixed-strings \
    --grep "update-self: merge upstream template ($TARGET_REF)")"
[ -z "$(git diff --name-only "$MERGE^1" "$MERGE" -- '*pyproject.toml' '*uv.lock')" ] \
    || uv sync --all-packages --frozen
[ -z "$(git status --porcelain)" ] || { echo "commit your own changes first" >&2; exit 1; }
uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py --stamp
git add -A .agents/skills
git diff --cached --quiet || git commit -m "Record skill-check exemptions"
```

The stamp records which skill checks each of the workspace's existing skills
fails, as an exemption in that skill's frontmatter, and removes one that has
gone stale; it changes nothing else. List its output lines under your
report's Validation. Never restructure a user's skill to clear what it
reports.

**That commit is not an edit of yours.** The block commits what the stamp
wrote, alone, under the exact subject `Record skill-check exemptions`. A
commit of that subject holding only that is left out wherever a rule here
reads your edits: it selects no suite and no boot in 4b, and it does not end
the clean-pull skip in 4c. Never put anything else into it, and never reuse
the subject. `references/worker/review-gates.md` has the test that tells it
from an edit.

**The workspace's apps are brought up to the new template on every pass**,
right after that block: read `references/worker/validation.md` ("The
workspace's apps") and run it.

On a clean pull with no local footprint and no edits of your own, the
environment gate finds no user package to check, every other condition is
false and nothing else here runs. Otherwise read
`references/worker/validation.md` and run each item whose condition holds.
Its Playwright item drives the page per
`data/.tasks/update-self/skill-at-target/.agents/shared/references/web-frontend-testing.md`.
When a gate or a suite fails on the workspace's own Python over a rule the
update changed, `references/worker/older-workspaces.md` ("Python from before
the packaged layout") says what to do. The rules are in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/running-python.md`
and
`data/.tasks/update-self/skill-at-target/.agents/shared/references/spec-summary.md`,
and the conversion guide is
`data/.tasks/update-self/skill-at-target/.agents/shared/references/python-packaging-migration.md`.

### 4c. Review gates

Before deciding either way, read `references/worker/review-gates.md`. It is
the full rule: what counts as an edit of yours, the scope, and the
keep-or-revert disposition for fix commits.

**Skip the gates only on a pure clean pull**, when all three hold:
`has_merge_work` is false; 4a found no user-created code depending on
anything the update changed, and no global-dependency bump with a
user-created dependent; and you authored no in-branch edits of your own
(the skill-exemption commit of 4b is not one).
**Otherwise run the real gates**
(`data/.tasks/update-self/skill-at-target/.agents/shared/references/review-gates.md`),
scoped to every file whose merged content differs from the target release.
4b's suites are their test gate, so select tests again only over what you
commit after it.

### 4d. Decide whether running agents need a restart

The apply restarts the services, never the agents: every chat and worker keeps
the harness process it had, which loaded its binary and some of its config
once, when it started. After a successful apply the lead restarts them all
(itself last) when the update changes what those processes loaded, and
otherwise only those whose mngr-written files the new mngr would rewrite.
**Whether all of them restart is decided by rule**; record the verdict and its
evidence in your report. The mechanical half is a command, run from the tree
the live workspace runs (`footprint-ranges`' `update_base`, the same base Step
4's update range reads from) to `HEAD`, wherever 4c's fix commits left it.
After a rolled-back update that tree is the commit under Step 1's rollback
reverts: the reverts, and a merge made on top of them, already carry a release
the running agents never loaded:

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
RANGES=data/.tasks/update-self/footprint-ranges.json
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    footprint-ranges --target "$TARGET_REF" > "$RANGES" || exit 1
LIVE=$(jq -r .update_base "$RANGES")
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    agent-restart-verdict --before "$LIVE" --after HEAD
```

Its `triggers` name every change it knows makes a restart **needed**: a
harness version pin in `system/scripts/setup_system.sh`, an
`[agent_types.*]` `version` in `.mngr/settings.toml`, or the `AGY_VERSION`
the Antigravity installer (`system/scripts/agy_install.sh`) pins (the apply's
provisioner installs the new binary, but a running agent keeps executing the
old one), and code a harness loads into its process at start
(`.pi/extensions/**`). When `needed` is `true`, the verdict is `needed`, and
its triggers are the evidence. When it is `false`, read the rest of the diff
(`git diff
--name-only "$(jq -r .update_base data/.tasks/update-self/footprint-ranges.json)"
HEAD`) for what the command cannot see, which also makes a restart
**needed**:

- **A harness extension or plugin tree the update adds**, like
  `.pi/extensions/`, that a harness loads when it starts. Name it for the
  command too, as a `submit-upstream-changes` candidate, so the next update
  sees it.
- **Other harness config whose live reload you cannot establish** (for example
  `.codex/hooks.json`): a harness that re-reads it on its own needs no
  restart, but only its documentation can tell you that, and when it does not
  say, count it as loaded at start. A restart of an idle agent is cheap; an
  agent left on half-applied config is not.

A restart is **not needed** for:

- **`.claude/settings.json`**: Claude Code's file watcher picks up edits to
  it, hooks included, in a running session.
- **A script a hook or tool runs** (`system/scripts/agent_*.sh`, a guard's
  checker): each call runs the file as it is on disk.
- **An agent's launch command, arguments or environment** (`[agent_types.*]`
  in `.mngr/settings.toml` other than `version`), and files mngr writes into
  an agent's state directory when it creates the agent (a move of the mngr pin
  can change these): mngr records both at create, and a restart replays them
  unchanged. A launch command, arguments or environment reach only agents
  created after the update. The mngr-written files need no verdict here: they
  reach every existing agent that is stopped when the update lands (the chats
  the lead pauses among them), and the lead's restarts bring each running one
  whose files the new mngr would rewrite back on them, whatever this verdict.
  When a change that reaches only new agents matters to the user, say so under
  **Agent restarts** so the results message can offer a fresh chat.

When the rule is unclear for a file (a new harness, a config file whose
loading you cannot place), that is a `question` gate (Step 6), and the
fallback is a restart.

## 5. Gather the "what's new" inputs

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
BASE=$(cat data/.tasks/update-self/base.txt)
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    changelog-entries --base "$BASE" --target "$TARGET_REF" \
    --out data/.tasks/update-self/whats-new.md
```

`data/.tasks/update-self/whats-new.md` is what you digest: for each release
newer than the workspace's (`release` in the printed JSON), newest first, its
section of the target's root `CHANGELOG.md`, plus `[Unreleased]` when the target
has unreleased changes. `sections` names each one. Repeat any `note` in your
report. Read a long file in parts.

## 6. Report back

Take the frontmatter parse, the report frontmatter, and the body shapes from
`data/.tasks/update-self/skill-at-target/.agents/shared/references/worker-reporting.md`
(`<TASK_FILE>` -> `data/.tasks/update-self/task.md`). Deliver the report **by
hand**, not with that reference's `report` subcommand, which the
workspace's launcher may not have: write the file and copy it into place
yourself.

```bash
mkdir -p data/.tasks/update-self/reports
# write the frontmatter + body to data/.tasks/update-self/reports/report.md, then:
cp data/.tasks/update-self/reports/report.md "$LEAD_WORK_DIR/$FINISH_REPORT_PATH"
```

If `LEAD_WORK_DIR` is unset, copy to `$FINISH_REPORT_PATH` under the main
worktree of this same repo rather than ending the pass with the report only
in yours.

A `done` is delivered once, from a clean worktree: before the copy, commit or
discard whatever `git status --porcelain` prints. A change you commit there is
an edit of yours, so 4b and 4c run over it before you report. A file your
report names as evidence is neither committed nor discarded: move it under
`data/.tasks/update-self/`, which git ignores. The lead acts on the copy as
soon as it lands, so leave your branch and the report as they are after it,
until the lead writes back.

Valid `name:` values:

- **`question`** (`type: gate`): say which case in the first line, then stop
  and resume on the lead's reply.
  - A genuine, unresolvable merge conflict: the file, what each side did, the
    options.
  - The scope escape hatch of 4a (the impact analysis), 4b (a validation
    item), 4c (the review gates) or 4d (the agent-restart rule): which rule,
    its conditions as you read them, your situation, what you would do
    instead.
  - A gate command shed for memory: which command, and what it needs.
  - A failing test you believe the merge did not cause, though neither tree
    before the merge reproduces the failure: the test, what you ran, and why.
  - A **customization the update cannot keep** (the 4b verdict): what the
    user built, what the update does to it, the adaptation you attempted and
    why it failed, the before/after evidence (paths in your worktree), and
    the options. Only this one reaches the user. An app you cannot convert to
    a record (`references/worker/validation.md`, "The workspace's apps") is
    one: name it, with `migrate`'s JSON line and the `app.toml` you tried.
- **`done`** (`type: status`): merged, triaged and validated on
  `mngr/update-self`. Before you write its body, read
  `references/worker/report.md`, which lists the sections it must carry; a
  report missing one is sent back.
- **`stuck`** (`type: status`): you could not reach a clean, validated merge,
  or you hit the provisioning escape hatch. One sentence on what blocked you
  and where the work stands. Never report `done` on a merge whose suites or
  boots fail, apart from an app's suites reported under **App follow-ups**
  (`references/worker/validation.md`, "The workspace's apps") and a test that
  file's "Suites, lint, ratchets" calls pre-existing.

## 7. Catch up when the lead's `HEAD` moved

The apply lands your branch only by fast-forward, so anything another chat
committed after you branched makes it refuse. The lead then replies asking
you to catch up to its current `HEAD`. Your validated merge stands: follow
`references/worker/catch-up.md` to bring the workspace's new commits into
your branch and validate only what they change.

## 8. Retry after the apply rolled back

When the lead's apply of your branch rolls back, the lead deals with the
cause and asks you to retry: follow `references/worker/catch-up.md` ("Retry
after the apply rolled back").
