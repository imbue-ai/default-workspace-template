# Worker: validation items (the worker guide's Step 4b)

Run each item whose condition holds, in this order, and no other. Record
which items ran and why, with each condition and whether it held, in your
report.

## Contents

- Environment gate
- The workspace's apps
- Suites, lint, ratchets
- Isolated-service boots
- Playwright
- Customization survival

## Environment gate

**First.** It has two checks, and each has its own condition.

**The root, when a manifest or lockfile is in the merged set**: `uv lock
--check`, then `uv sync --all-packages`. A failure here is a precise blocker:
an unparseable root lock means no service in the workspace can start. Fix it
before running anything else.

**The user packages, when the merge changed any `pyproject.toml` or `uv.lock`
at all, merged or pulled in.** A user package (an app, service or library the
workspace built) is a standalone project with its own lock, and that lock
resolves the shared libraries and the mngr pin. A clean pull that moves
either leaves it stale, and the package's program, which syncs `--locked`,
would not start once the update is applied.

```bash
python3 system/scripts/workspace_bare_scripts/user_packages.py check --lock
```

It names each user package with a problem and says what the problem is, and
prints nothing when they are all sound or the workspace has none. When it
names one, first sync the venv if the root check did not
(`uv sync --all-packages --frozen`): the commands that fix a package run from
it.

- A lock that is out of date: relock every user package with `uv run
  --no-sync user-package-migration relock --all`, never by hand-editing a
  lock. It takes the libraries before the packages that use them, since a
  library's sources reach every package that takes it, and moves a package's
  own stale pin to the root's before it locks. Commit what it changed: the
  locks, and each `pyproject.toml` it reports a source held to the root's in.
  A package it reports `skipped` waits on the library named beside it: fix
  that one, then run it again.
- A user package that is not a standalone project, or a failure here or in
  the suites below on the workspace's own skills, apps, services or docs that
  the update's changelog ties to a changed rule: convert or fix it as
  `worker/older-workspaces.md` ("Python from before the packaged layout")
  says.

## The workspace's apps

**Runs on every pass, once the venv is synced** (the skill-exemption block of
the worker guide's Step 4b syncs it): a change to what is generated for an
app touches neither a manifest nor a lockfile. Each `app-install` command
prints one JSON line whose `result` says what happened.

**Every app the workspace built has a record when the update lands.** An app
from before records runs from a hand-written program file the template no
longer maintains, so converting it is part of the update, never a follow-up.

1. List the apps that have no record:

   ```bash
   uv run --no-sync pytest -q -p no:cacheprovider --no-cov \
       system/test_app_manifests.py::test_every_app_the_workspace_built_has_a_record
   ```

   Its failure names each one, by its directory under `system/apps/`. Convert
   each as `worker/older-workspaces.md` ("Apps from before app records")
   says, then run it again: it passes once every app has a record.
2. `uv run --no-sync app-install regenerate`, so a change this template made
   to what is generated reaches every app; commit any file it lists under
   `changed_paths` (`update-self: regenerate the apps' program files`).
   `reassigned_ports` names each app that was given a new port because two
   shared one; say so under **Impact analysis**. `collision` wrote nothing
   and names, under `problems`, a skill an app carries that would take the
   place of one the workspace or another app holds.
3. `uv run --no-sync app-install check`. `inconsistent` names each problem.
4. For each app `migrate` converted or `regenerate` listed a file of (and for
   no other), `uv run --no-sync app-install verify <name> --template
   <target>`, with the version this update brings in
   (`minds-v<major>.<minor>.<patch>`). Before the first one, build the
   frontends in your worktree (`uv run --no-sync app-manifest
   ensure-frontends`): an app's own tests can read the shell's built bundle,
   and fail without it.
   `verify` runs the app's own checks and, on `verified`, writes that
   version to the app's record and commits it. `tests_failed` wrote
   nothing, and its `detail` ends with the failing tests.

An app these commits changed gets the suites below and its isolated boot as
any converted package does.

An app you cannot convert holds the update: it is a customization the update
cannot keep, the `question` gate of the worker guide's Step 6. A
`collision`, an `inconsistent` in an app's own files, a `tests_failed`, any
other failure of items 2 to 4, and a failure in the suites of an app they
changed are that app's follow-up, never a reason to hold the update: one
`regenerate` refused keeps running as it was, and one whose `verify` or
suites failed lands on the files these steps committed. Report each under
the report's **App follow-ups** with the command's JSON line, and the lead
dispatches a repair worker for the app once the update has landed. Do not
run `app-install link` here. It moves the workspace's own branch and is
refused in a worktree; the lead runs it after the apply
(`after-the-apply.md`).

## Suites, lint, ratchets

**Runs for what the merged set, the update's changes to the user's
creations, 4a's impacted consumers, and your own edits can reach, and for
nothing else.** With none of them, no suite runs at all.

The test selector names the suites from those paths: each changed package's
or skill's own tests, the suites of whatever declares a dependency on it, the
frontend checks, the repo guards, and the full root suite for a path in no
package or skill or in a package the root project depends on. A set made only
of documentation selects nothing.

What goes in:

- The merged set.
- The update's changes inside a creation that carries local content (every
  creation whose scope files, `.local.json` and `.update.json`, both list
  files inside its footprint). These go in by rule, so the user's own tests
  of it run whether or not a file changed on both sides.
- What 4a found impacted by search or reasoning, through
  `impacted-paths.txt`. No file means 4a found none, or did not run.
- Your own edits. Commit them first: the `git diff` lines read commits. They
  list what you changed on top of the merge, on each side of the
  skill-exemption commit (`Record skill-check exemptions`), which is not an
  edit of yours and selects nothing.

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
MERGE="$(git log --merges -1 --format=%H --fixed-strings \
    --grep "update-self: merge upstream template ($TARGET_REF)")"
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    classify-merge --local "$MERGE^1" --target "$TARGET_REF" \
    > data/.tasks/update-self/classify.json
STAMP=$(git log -1 --format=%H --fixed-strings \
    --grep "Record skill-check exemptions" "$MERGE..HEAD")
{ jq -r '.merged[].path' data/.tasks/update-self/classify.json
  for update in data/.tasks/update-self/scopes/*.update.json; do
      [ -e "$update" ] || continue
      jq -e '.diff.inside_footprint | length > 0' "${update%.update.json}.local.json" >/dev/null \
          && jq -r '.diff.inside_footprint[]' "$update"
  done
  cat data/.tasks/update-self/impacted-paths.txt 2>/dev/null
  if [ -n "$STAMP" ]; then
      git diff --name-only --no-renames "$MERGE" "$STAMP^"
      git diff --name-only --no-renames "$STAMP" HEAD
  else
      git diff --name-only --no-renames "$MERGE" HEAD
  fi; } | sed '/^[[:space:]]*$/d' | sort -u \
    > data/.tasks/update-self/validate-paths.txt
[ -s data/.tasks/update-self/validate-paths.txt ] \
    && uv run --frozen --package app-manifest app-manifest select-tests \
        --diff-base "$MERGE^1" \
        $(sed 's/^/--path /' data/.tasks/update-self/validate-paths.txt)
```

`--diff-base` here only names what a merged `uv.lock` is compared against, so
a lock that upgraded a package selects the suites that depend on it.

Run every printed line, in order, plus `uv run --no-sync ruff check` when a
Python file is in the list. When a test fails or a command is shed, read
`data/.tasks/update-self/skill-at-target/.agents/shared/references/review-gates.md`
and handle it the way it says, naming a flaky test under your report's
Validation.

Your change is the merge, so two trees come before it: `$MERGE^1`, the
workspace before the update, and `$TARGET_REF`, the release alone. Rerun a
failing test on each one that holds it (a test absent from `$MERGE^1` arrived
with the update), the way that reference reruns one on the tree before a
change. A test that fails the same way on either tree is pre-existing: the
merge did not cause it, and it does not hold back a `done`. The same way
means the same error and message at the same assertion, not just a failure
of the same test: one test can fail on one tree for the update's change and
on the other for something else. Every run, reruns included, is on this
workspace's own toolchain (the Node and Python its setup pins): a failure
only another machine's versions produce says nothing about the merge, and
can hide one that does. A failure on
`$MERGE^1` does not count when it comes from a package whose version the
merge changed (a `pyproject.toml` or `uv.lock` in its diff): the rerun keeps
your branch's venv, and the workspace before the update never ran that
package. A failure in the suites of an app that "The workspace's apps" makes
that app's follow-up does not hold a `done` back either. Any other failing
test does, one you believe the merge did not cause included: that one is a
`question` (the worker guide's Step 6), and the lead's answer says whether it
is pre-existing.

mngr's own suite runs in its repo, not here.

## Isolated-service boots

**Runs for each service with a file in the merged set, and for each service
4a found impacted that carries local content of its own**: one the workspace
created, or a built-in one it has modified (a file of it in `local_only`).

Boot it against a scratch data copy through
`.agents/shared/scripts/agents_shared/serve_isolated_instance.py` (the
`update-app` skill describes it), never the live store.

A service that arrived exactly as upstream shipped it is not booted here:
upstream tested it, and for the shell and the chat app the apply pre-flights
the merged copy itself before anything live restarts. Every other built-in
program that arrived clean lands on upstream's testing alone, caught after
the restart only by the apply's probes and rollback; that is the coverage
this rule gives up, on purpose. A boot runs on the host's global toolchain,
so it does not exercise a global-dependency bump.

## Playwright

**Runs for a web surface (the shell or a user service) only when the merge
needed nontrivial merge work there.**

For the shell, build the frontends in your worktree: `uv sync
--all-packages`, then `uv run --no-sync app-manifest ensure-frontends`. One npm
workspace emits all eight bundles: the shell's, the chat app's, the Getting
Started app's, the Files app's, the Routines app's, the Screen's, the Style
Guide's, and the Onboarding checklist's. Before you drive it, read
`data/.tasks/update-self/skill-at-target/.agents/shared/references/web-frontend-testing.md`.

Those eight bundles are what the lead's apply installs live
(`--worker-bundle`, one per app, installed only as a set), so name all eight
locations in your report.

## Customization survival

**Runs for every user creation the update touches**: workspace-added apps,
widgets and skills; user-modified built-in surfaces; apps hooking into the
shell's API or state.

For a manifest app that set is read off the scope files: every creation
whose `.local.json` and `.update.json` both list files inside its footprint,
checked over the files the `.update.json` names. A creation 4a found coupled
through an interface joins it whether or not its footprint shows a change.

Verify the *merged result* still carries each one in substance. Suites
passing is not the bar. For a visual surface, screenshot the merged instance
you booted and the running workspace's surface (read-only) for the before
picture, and actually look at the pair. For an app or integration, exercise
its hook points. Classify each:

- **Intact.**
- **Intact-but-changed** (moved, restyled). Never blocks. Record it with the
  before/after evidence, so the lead can offer to restore the old
  arrangement.
- **Cannot be kept**: no place for it on the new base, or broken and your
  attempts to re-fit it failed ("tried and failed", never "looks hard"). This
  is the one verdict that stops the pass: raise it as a `question` gate (the
  worker guide's Step 6) with the evidence and options, and never let it ride
  into `done`. A conflict where every resolution breaks the creation lands
  here too.
