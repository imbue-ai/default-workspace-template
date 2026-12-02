# Update-self worker guidance

You are the background worker for a safe update-self pass, in your own worktree
branched off the lead's `HEAD`. Merge the target upstream ref, triage the
conflicts, validate what reconciled, and report a "what's new" summary. **You
never restart a live service or apply anything to the live workspace** -- you
validate in isolation and report; the lead runs the apply.

The deterministic pieces (target resolution, merged-vs-pulled classification,
changelog gathering, the rollbacks to undo) live in
`data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py`
-- call it, don't reimplement. That staged path is the copy of the update-self
flow shipped with the version being updated to (the lead staged it and it was
synced into this worktree with the runtime dir); reference it by literal each
time (each bash invocation is a fresh shell) and run it from your worktree
root. The lead staged the target release's `.agents/shared/` beside it, and this guide names those files
by their staged path; when one of them names a further `.agents/...` path, read
the copy under `data/.tasks/update-self/skill-at-target/` if one is there, else
your worktree's. Impact analysis (who depends on a changed file) is deliberately *not*
scripted; Step 4a is your recipe for it.

## 1. Resolve inputs

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
```

Sets `LEAD_AGENT`, `LEAD_WORK_DIR`, `FINISH_REPORT_PATH`, and `TARGET_REF`. If the worktree has
no `.venv`, `uv sync --all-packages` once. Ensure the ref is present:

```bash
# Complete a --depth 1 clone's history first (a no-op elsewhere); see
# references/heal-shallow-history.md.
if [ -f "$(git rev-parse --git-common-dir)/shallow" ]; then
    git fetch --unshallow upstream
fi
git fetch upstream --tags --force
BASE=$(git merge-base HEAD "$TARGET_REF")
```

**An empty `BASE` means the histories share no commit** (the lead's Step 3a
bridge is missing): report `stuck` saying so. Never merge with
`--allow-unrelated-histories` -- with no base, every file the two sides hold
differently conflicts and every file the release deleted silently survives, so
even a clean-looking result cannot be told from a good update.

**A pass after a rolled-back update must revert the rollback first.** The
apply rolls back as a *forward revert*, so `HEAD` carries a `Roll back update
apply (restore to ...)` commit on top of the landed merge: git then counts that
release's content as already merged, and a plain `git merge "$TARGET_REF"` --
of the same release or a newer one -- lands only what the target changed since,
a tree that is the old release plus a few files, which the apply's probes
cannot tell from a good update. `pending-rollbacks` lists every rollback of an
earlier update that nothing has undone yet, newest first; revert each on
your branch before merging (a `both added` conflict on a file the target changed
since is resolved by taking the target's version). It skips a rollback an
earlier retry already reverted, and a user's rollback of an app change, which is
theirs to keep. The apply refuses a merge that leaves one in place.

```bash
ROLLBACKS=$(python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    pending-rollbacks --target "$TARGET_REF")
for ROLLBACK in $ROLLBACKS; do git revert --no-edit "$ROLLBACK" || break; done
```

The loop stops at the first revert that conflicts. Resolve it, `git revert
--continue`, and run the block again: `pending-rollbacks` then lists only the
rollbacks still left.

## 2. Reason about the diff, then trial-merge

Preview the impacted classes and read the upstream diff for genuine
incompatibilities (a settings-schema change the running code can't parse, a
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

**Re-merge across the design-token rename before triage.** A release that moves the
design system's tokens (theme contract 1 to 2) rewrites every built-in frontend file, so
a workspace edit to one conflicts on lines whose only difference is the rename. This
renames the base and this workspace's side with the target's table and merges each
conflicted file again, staging the ones that come out clean; it does nothing when the
target has no rename table:

```bash
uv run --no-sync python \
    data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/rename_merge.py \
    --target "$TARGET_REF"
git diff --name-only --diff-filter=U
```

Triage each conflict still left; the first rule that applies wins:

- **Generated lockfiles (`uv.lock`, `package-lock.json`) -> regenerate, never
  side-pick or hand-merge.** Resolve the corresponding manifest first, then
  regenerate from it (`uv lock` in the lock's directory; `npm install
  --package-lock-only` for npm) and `git add` the result.
- **Agent-owned files -> keep local** (`PURPOSE.md`, `data/`):
  `git checkout --ours -- <path> && git add <path>`.
- **The template's changelog -> take the target's side**: `git checkout
  --theirs -- <path> && git add <path>` for the root `CHANGELOG.md` and
  `UNABRIDGED_CHANGELOG.md`, and `git rm <path>` for a `changelog/` entry file
  the target deletes (its text has moved into those two files). When the
  workspace's side holds text the target's lacks (its own lines in a root
  file, or its edit to an entry file), first save the workspace's version to a
  new path outside any `changelog/` folder (`git show :2:<path> > <new path>`)
  and name the move in your report.
- **Mixed files (`AGENTS.md`, `CLAUDE.md` and similar) -> merge by judgment.** Keep the
  agent-specific customizations, fold in the upstream additions. Side-picking
  one side of a code file outside the agent-owned rule is a last resort, and
  "ours is a superset" is a claim you must **verify, not assert**: diff the
  discarded side against the base and account for every change in it --
  present in the kept version, or knowingly dropped and named as dropped in
  your report. A wholesale side-pick still goes through the 4c review gate.
- **Files untouched locally -> take upstream**: `git checkout --theirs --
  <path> && git add <path>`.
- **No clear resolution -> gate, as a last resort.** Only after you have
  genuinely tried to reconcile (both rewrote the same region incompatibly and
  the answer depends on intent you cannot see) write a `name: question` gate
  (Step 6) describing the file, what each side did, and the options; push and
  stop. The lead decides (defaulting to this workspace's current behavior)
  and replies; apply the reply and continue.

**Lockfiles need attention even without a conflict.** Git auto-merges two
divergent `uv.lock`s into a semantically invalid file (duplicate `[[package]]`
entries), which has bricked a live workspace before. When `classify-merge`
shows a lockfile changed on **both** sides relative to the base, discard the
auto-merge and regenerate before committing, even with no conflict reported.

No conflicts at all -- after the lockfile check -- means a clean pull; commit.

## 3. Commit with the marker subject

Commit with the exact subject (tools classify built-in code by the
`update-self:` prefix -- never reword it):

```bash
git commit -m "update-self: merge upstream template ($TARGET_REF)"
```

If a fix needs a new dependency, add it and commit the manifest change so it
is in the merge. **Do not touch `docs/VERSION_HISTORY.md`**: the entry records
the merge commit sha, which does not exist until the lead lands your branch,
so the apply writes it.

## 4. Classify and validate the merged set

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    classify-merge --local HEAD^1 --target "$TARGET_REF"
```

`HEAD^1` is pre-merge local; `HEAD` is the merge. **Validation depth is scoped
to the merged set** (the reconciled files); a clean pull-in is trusted as
upstream-tested. The impact analysis below covers *every* upstream-changed
file, pulled-in ones included: upstream's testing never answers the local
question of who depends on the file -- but only a workspace that has files of
its own can have a dependent. The output's `local_only` list is the
workspace's own content beside the merged set, and `has_local_footprint` says
whether any local content at all -- `local_only` or merged -- is outside the
docs class; both 4a and 4b read it.

**When `has_local_footprint` is true, also resolve the user's creations by
footprint** before 4a. Every app with an `app.toml` has a footprint the
manifest library computes -- its directory, the supervisord drop-ins that run
it, and the paths it claims as references: in its record
(`system/config/apps/<name>.toml`) for an app that has one, whose footprint
also holds the record and the links to the skills it carries, and in its
manifest's `[[references]]` for any other app -- and reading it
over two ranges answers by rule what 4a and 4b otherwise judge by hand:
whether the creation carries the workspace's own content, and whether the
update reached it.

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py 'data/.tasks/update-self/task.md')"
SCOPES=data/.tasks/update-self/scopes
RANGES=data/.tasks/update-self/footprint-ranges.json
rm -rf "$SCOPES" && mkdir -p "$SCOPES"
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    footprint-ranges --target "$TARGET_REF" > "$RANGES" || exit 1
for manifest in system/apps/*/app.toml; do
    package=$(basename "$(dirname "$manifest")")
    uv run --frozen --package app-manifest app-manifest footprint "$manifest" \
        --diff-base "$(jq -r .local_base "$RANGES")" \
        --diff-ref "$(jq -r .local_ref "$RANGES")" \
        --out "$SCOPES/$package.local.json" || exit 1
    uv run --frozen --package app-manifest app-manifest footprint "$manifest" \
        --diff-base "$(jq -r .update_base "$RANGES")" \
        --diff-ref "$(jq -r .update_ref "$RANGES")" \
        --out "$SCOPES/$package.update.json" || exit 1
done
```

`footprint-ranges` names the two ranges: the local range is what the
workspace itself changed since it forked from the target's line, and the
update range is what the update changes in the tree the live workspace runs.
Both are anchored on this pass's merge commit rather than on `HEAD`, so a fix
you commit on top of it, and any rerun, reads the same two sides; the command
shifts them for a pass after rolled-back updates, and refuses when the latest
merge commit it finds does not merge `$TARGET_REF` (an earlier update's merge
carries the same subject). `--package app-manifest` installs the library from
the merged tree, which a workspace from before the app model has none of (the
root project does not depend on it), and `--frozen` keeps the command from
re-locking the merged tree before 4b's environment gate has checked it.

`<package>.local.json`'s `diff.inside_footprint` is the creation's own
content: every file of its footprint in which the workspace differs from the
base (all of them for an app built here, the modified ones for a built-in app
the user changed). Empty means the creation is upstream's exactly as shipped,
so the footprint evidence names no customization of it to carry -- it does
not exempt the app from any gate the rules below apply to the merged set.
`<package>.update.json`'s `diff.inside_footprint` is what the update changed
inside that same footprint. A creation with both non-empty is one **the update
touches**: 4a names it and its `references` as consumers, and 4b's
customization survival covers it over exactly the files the `.update.json`
lists. A creation with local content that the update did not reach by
footprint is still a consumer for 4a to find by grep and interface coupling
(its steps 2 and 3): the footprint is what the app owns, not what it depends
on.

Two limits of this evidence. The footprint is read from the merged tree, so
the local side is measured against the merged manifest: a local edit under a
path the update removed from the manifest (a dropped `[[references]]` entry, a
program moved out of the app) falls outside it, and the manifest's own diff in
`.update.json` is the sign to look. And the update range is what the merge
changed against the local side, so a conflict you resolved wholly to the local
side shows no update change there; the discarded-side accounting (Step 2)
carries that case.

A `footprint` command that fails names a manifest the merged tree can no
longer satisfy -- most often a `[[references]]` path the update deleted or
moved. That is merge work: fix the reference in your branch (the root suite's
`system/test_app_manifests.py` holds every manifest to it) and rerun the
block; never drop the creation from the loop. An app directory with no
`app.toml` has no footprint the library can compute, so its directory is its
footprint, read by hand as before; a workspace-added skill has no footprint
the update can reach at all and stays a consumer for step 2 to find.

### 4a. Identify impacted services, skills, and creations

**Whether this analysis runs is decided by rule.** It exists to find a
*user-created* consumer of what the update changed. When `has_local_footprint`
is false -- the workspace's only divergence from the base is prose (the
version history every apply rewrites, a `PURPOSE.md`) -- there is no code of
the user's for anything to depend on: skip the whole of 4a except the
provisioning paragraph at its end, record the footprint evidence
(`has_local_footprint: false` plus the `local_only` paths) in your report, and
go to 4b. Every impacted consumer is then built-in, restarted by the apply and
tested upstream. Enumerating consumers, grepping for retired names, and
reasoning about coupling all exist to find user code, and with none to find
they only spend the user's time. The footprint is read from git, and a
scheduled task is a routine, a tracked `system/routines/<id>.toml` whose
`command` or `skill` names what runs: grep the `command` fields of every
definition for any path the update deleted or renamed
(`git diff --name-status --diff-filter=DR "$BASE" "$TARGET_REF"`), and match
each `skill` against the `.agents/skills/<name>/` directories that diff deleted
or renamed; a hit is a user-created consumer, and 4a runs in full. One consumer the footprint still
cannot see is a cron drop-in from before routines existed that
`routines migrate-cron` left in place: those live under the gitignored
`data/.state/cron.d`, and your worktree holds none of them (the launcher syncs
only this run's `data/.tasks/update-self/` into it), so read the lead's copy.
On this branch, list `$LEAD_WORK_DIR/data/.state/cron.d` -- the main worktree
of this same repo when `LEAD_WORK_DIR` is unset, as in Step 6, since a
directory you cannot read answers exactly like a workspace with no such entry
-- and grep its lines the same way. If you believe the
analysis should run anyway in a situation this rule does not cover, that is a
`question` gate (Step 6), never a silent widening. When `has_local_footprint`
is true, run all of it.

Exploration work, for every changed `system/scripts/**`, `system/libs/**`,
`system/services/**`, `system/apps/**`, `system/vendor/**`, and `.agents/**`
path. A move of the mngr pin (`pyproject.toml`, `[tool.uv.sources]`) is the
largest surface an update moves; mngr's changelog entries between the two
commits announce removed behavior in prose that no test failure surfaces --
read them (in the public repo at https://github.com/imbue-ai/mngr) and grep the
workspace for every name they retire (an environment variable, a port, a
command).

1. **Enumerate the consumer universe** up front: every
   `system/supervisord.conf.d/` program (and what its `command` invokes), every
   app or service under `system/services/` and `system/apps/`, every
   workspace-added skill under `.agents/skills/`, and any cron or scheduled
   runners. When Step 4 wrote scope files, start from them: they already name
   every manifest app with local content and, through `references`, the
   skills, scripts and docs each claims -- the part of this list that is
   declared rather than discovered.
2. **Search for dependents of each changed file**: its path, basename, and
   importable module name; follow each service's code into the shared scripts
   and libs it calls; check skills' `SKILL.md` and scripts, and the paths an
   app claims as references (in its record when it has one, else in its
   `app.toml`'s `[[references]]`). For a manifest app with a
   Step 4 scope file that last search is already done: its `.update.json`
   lists the update's changes inside its footprint, references included, and
   a hit there is an impacted consumer. If the update adds reference- or
   dependency-declaration machinery, write the declarations it expects.
3. **Reason about interface-level coupling no grep finds**: an API surface (the
   system interface HTTP API, a shared data file's format, a script's CLI
   flags) has callers that reference no file of it.
4. **Bias toward "impacted" when uncertain**, and record what you checked and
   how, so the lead sees the coverage. List each impacted creation in
   `data/.tasks/update-self/impacted-paths.txt` as 4b's suites step describes,
   so its tests run in the same gate.
5. **Verify "workspace-added" by provenance, not directory**: a path is
   built-in if it exists at the target ref (`git ls-tree -r --name-only
   "$TARGET_REF" -- <dir>`; empty output = genuinely workspace-added).
   Mislabeling built-in code as the user's misattributes pre-existing issues.

The apply restarts the services agent (every supervisord program) on every
apply, so built-in services need no naming for a restart; what only your
analysis can name is a *user-created* consumer -- an app, widget or skill of
the user's that reads something the update changed. An impacted service still
gets validated below; an impacted skill gets validated per its own contract.

**Provisioning files** (`system/scripts/setup_system.sh`, the installers it
chains, `.mngr/**`) and **global-dependency bumps** always count as impacted
even though nothing imports them; work them per
`references/worker-provisioning-changes.md` and report each there.

**A user app on port 8090 or 8091 is moved.** Those are the Screen's service
and neko ports, which older scaffolds could hand out, breaking the Screen. Move
any workspace-added app on either to a free port in your branch (its program
line's `--url` and its runner's `PORT` default), and name the move under
**Impact analysis**.

### 4b. Validate

**Validation depth is decided by rule, not by judgment**, the same way the
review gates are (4c): each item below names the condition that runs it, and
an item whose condition does not hold is skipped, not run "as extra coverage".
A file you edited yourself in the branch reads as merged content for every one
of those conditions -- `classify-merge` ran on the pre-merge local ref and
cannot see your edits (4c) -- so a 4a mirror edit selects its project's suite
and its service's boot. On a clean pull with no local footprint and no edits
of your own, every condition is false and nothing here runs. The suites would
test upstream's own code, which upstream already tested; so would the boots,
of services that arrived exactly as upstream shipped them; and on a two-core
workspace the full set costs over half an hour, which is what the user waits
through. Widening the scope is the one deviation this rule never licenses; if
you believe something should run in a situation the rule does not cover, that
is a `question` gate (Step 6). Record which branch applied, with its evidence,
in your report.

- **Environment gate first**, whenever a manifest or lockfile is in the
  merged set: `uv lock --check` then `uv sync --all-packages` at the root, and
  for each user package (`python3 system/scripts/workspace_bare_scripts/user_packages.py list`;
  each is a standalone project with its own lock) `uv lock --check --project <package>`.
  A failure here is a precise blocker (an unparseable root lock means no service
  in the workspace can start); fix it before running anything else. A user
  package whose lock is stale after the merge (a shared library it uses or the
  mngr pin moved) is relocked with
  `uv run --no-sync user-package-migration relock <package>`,
  never by hand-editing its lock. A user package that is not standalone yet (the
  update that made them standalone; `system/test_user_packages_are_standalone.py`
  names it) is converted with the same command's `migrate`, after its `--dry-run`,
  whose output goes in your report, per `data/.tasks/update-self/skill-at-target/.agents/shared/references/python-packaging-migration.md`
  ("A user app, service or lib"). Each converted package then gets this step's
  suites, and an app or service its isolated boot, from its own venv. A failure here
  or in the suites below on the workspace's own skills, apps, services or docs
  that the update's changelog ties to a changed rule (for example a user
  skill's PEP 723 script that `system/test_entry_point_import_cost.py` cannot
  import, a user service whose program line runs under `uv run`, or a type
  error in a user skill or app) is fixed by following
  `data/.tasks/update-self/skill-at-target/.agents/shared/references/python-packaging-migration.md`.
  The workspace's own apps are brought to the layout this template expects in
  the same gate, once the venv is synced (below). These steps run on every
  update, whether or not a manifest or lockfile is in the merged set: a change
  to what is generated for an app touches neither. Each command here prints
  one JSON line whose `result` says what happened:
  - An app the workspace's agent built before apps had records (a directory
    under `system/apps/` that holds an `app.toml`, has no
    `system/config/apps/<name>.toml`, and is absent from the target template's
    tree: `git cat-file -e "$TARGET_REF:system/apps/<package>/app.toml"` fails)
    is converted with `uv run --no-sync app-install migrate <package>`, after
    its `--dry-run`, whose output goes in your report. `migrated` moved the
    app's routines into its directory and wrote its record, which lists what
    the app's manifest named under `[[references]]`, skills included;
    commit what it changed (`update-self: convert the <name> app`).
    `unconverted` changed nothing and lists why under `problems`; the app keeps
    running as it was, so report it under the update's follow-ups with those
    problems for the lead to hand to a repair worker, and do not hold the
    update for it.
  - Then `uv run --no-sync app-install regenerate`, so a change this template
    made to what is generated reaches every app; commit any file it lists under
    `changed_paths` (`update-self: regenerate the apps' program files`).
    `reassigned_ports` names each app that was given a new port because two
    shared one; say so under **Impact analysis**. `collision` wrote nothing
    and names, under `problems`, a skill an app carries that would take the
    place of one the workspace or another app holds: that app's follow-up,
    reported the same way.
  - Then `uv run --no-sync app-install check`. `inconsistent` names each
    problem; one in an app's own files is that app's follow-up, reported the
    same way.
  - Then, for each app `migrate` converted or `regenerate` listed a file of
    (and for no other), `uv run --no-sync app-install verify <name> --template <target>`,
    with the version this update brings in (`minds-v<major>.<minor>.<patch>`).
    It runs the app's own checks and, on `verified`, writes that version to
    the app's record and commits it (part of this gate, like the commits
    above). `tests_failed` wrote nothing: the app's follow-up, reported the
    same way.
  These commits are part of the environment gate, like a relock: they are
  mechanical, they are not edits of your own for the review gates of 4c, and
  an app they changed gets this step's suites and its isolated boot as any
  converted package does. A failure in any of these steps, or in the suites
  of an app they changed, is that app's follow-up and never a reason to hold
  the update: report it with the command's JSON line, and the lead dispatches
  a repair worker for the app once the update has landed. Do not run
  `app-install link` here. It moves the workspace's own branch and is
  refused in a worktree; the lead runs it after the apply (SKILL.md, 5c).
  Separately, before any suite or boot below runs, sync the venv
  (`uv sync --all-packages --frozen`) whenever the merge changed a
  `pyproject.toml` or `uv.lock` at all, merged or pulled in
  (`git diff --name-only "$MERGE^1" "$MERGE" -- '*pyproject.toml' '*uv.lock'`
  lists one, `$MERGE` as below): everything below runs `uv run --no-sync`,
  which never syncs, so it would otherwise run on the pre-merge environment.
- **Skill exemptions, on every run**, after the environment gate's sync when that
  ran: `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py --stamp`
  from the merged tree, then commit what it changed. It records which skill checks
  each of the workspace's existing skills fails, as an exemption in that skill's
  frontmatter, and removes one that has gone stale; it changes nothing else. Never
  restructure a user's skill to clear what it reports. List its output lines under
  your report's Validation.
- **Suites, lint, ratchets** for what the merged set, the update's changes to
  your creations, 4a's impacted consumers, and your own edits can reach, and
  for nothing else (with none of them, no suite runs at all). The test
  selector names them from those paths -- each changed package's or skill's
  own tests, the suites of whatever declares a dependency on it, the frontend
  checks, the repo guards, and the full root suite for a path in no package or
  skill or in a package the root project depends on; a set made only of
  documentation selects nothing.
  The update's changes inside a creation that carries local content (every
  creation whose Step 4 `.local.json` and `.update.json` both list files
  inside its footprint) go in by rule, so the user's own tests of it run
  whether or not a file changed on both sides. What 4a found impacted by
  search or reasoning goes in through `impacted-paths.txt`: one line per
  impacted creation, naming a file that stands for its whole suite (an app's
  `app.toml`, a skill's `SKILL.md`, a package's `pyproject.toml`, or a flat
  script itself); no file means 4a found none, or did not run:

  ```bash
  MERGE="$(git log --merges -1 --format=%H --fixed-strings \
      --grep "update-self: merge upstream template ($TARGET_REF)")"
  python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
      classify-merge --local "$MERGE^1" --target "$TARGET_REF" \
      > data/.tasks/update-self/classify.json
  { jq -r '.merged[].path' data/.tasks/update-self/classify.json
    for update in data/.tasks/update-self/scopes/*.update.json; do
        [ -e "$update" ] || continue
        jq -e '.diff.inside_footprint | length > 0' "${update%.update.json}.local.json" >/dev/null \
            && jq -r '.diff.inside_footprint[]' "$update"
    done
    cat data/.tasks/update-self/impacted-paths.txt 2>/dev/null
    git diff --name-only --no-renames "$MERGE" HEAD; } | sed '/^[[:space:]]*$/d' | sort -u \
      > data/.tasks/update-self/validate-paths.txt
  [ -s data/.tasks/update-self/validate-paths.txt ] \
      && uv run --frozen --package app-manifest app-manifest select-tests \
          --diff-base "$MERGE^1" \
          $(sed 's/^/--path /' data/.tasks/update-self/validate-paths.txt)
  ```

  Commit your own edits first: the `git diff` line reads commits.
  `--diff-base` here only names what a merged `uv.lock` is compared against,
  so a lock that upgraded a package selects the suites that depend on it. Run
  every printed line, in order, plus `uv run --no-sync ruff check` when a Python file is
  in the list, and handle a failing test and a shed command the way
  `data/.tasks/update-self/skill-at-target/.agents/shared/references/review-gates.md` says, naming a flaky test under
  your report's Validation; the tree before
  your change, for attributing a failure, is `$MERGE^1` (a test absent there
  arrived with the update). mngr's own suite runs in its repo, not here.
- **Isolated-service boots** for each service with a file in the merged set,
  and for each service 4a found impacted that carries local content of its
  own -- one the workspace created, or a built-in one it has modified (a
  file of it in `local_only`) -- against a scratch data copy via
  `.agents/shared/scripts/agents_shared/serve_isolated_instance.py` (see `update-app`),
  never the live store. A service that arrived exactly as upstream shipped
  it is not booted here: upstream tested it, and for the shell and the chat
  app the apply pre-flights the merged copy itself before anything live
  restarts. Every other built-in program that arrived clean lands on
  upstream's testing alone, caught after the restart only by the apply's
  probes and rollback; that is the coverage this rule gives up, on purpose.
  This runs on the host's global toolchain, so it does not exercise a
  global-dependency bump.
- **Playwright** for a web surface (system interface or a user service) only
  when the merge needed nontrivial merge work there. For the system interface,
  build the frontends in your worktree (`uv sync --all-packages`, then `cd
  system && npm ci && npm run build`: one npm workspace emits the shell's bundle,
  the chat app's, the Getting Started app's, the Files app's, the Routines
  app's, the Screen's, the Style Guide's, and the Onboarding checklist's) and drive it per
  `data/.tasks/update-self/skill-at-target/.agents/shared/references/web-frontend-testing.md`. Those eight bundles
  are what the lead's apply installs live (`--worker-bundle`, one per app,
  installed only as a set) -- name all eight locations in your report.
- **Customization survival** -- for every user creation the update touches
  (workspace-added apps, widgets and skills; user-modified built-in surfaces;
  apps hooking into the system interface's API or state), verify the *merged
  result* still carries it in substance. For a manifest app that set is read
  off the Step 4 scope files -- every creation whose `.local.json` and
  `.update.json` both list files inside its footprint, checked over the files
  the `.update.json` names -- and a creation 4a found coupled through an
  interface joins it whether or not its footprint shows a change. Suites
  passing is not the bar. For a visual surface, screenshot the merged instance
  you booted and the running workspace's surface (read-only) for the before
  picture, and actually look at the pair; for an app or integration, exercise
  its hook points. Classify each: **intact**; **intact-but-changed** (moved,
  restyled -- never blocks; record it with the before/after evidence so the
  lead can offer to restore the old arrangement); **cannot be kept** (no place
  for it on the new base, or broken and your attempts to re-fit it failed --
  "tried and failed", never "looks hard"). Cannot-be-kept is the one verdict
  that stops the pass: raise it as a `question` gate (Step 6) with the
  evidence and options; never let it ride into `done`. A conflict where every
  resolution breaks the creation lands here too.

### 4c. Review gates

Whether the gates run is decided by a rule, not by your judgment; apply it and
record which branch applied, with its evidence, in your report. **Skip the
gates only on a pure clean pull**: `has_merge_work` false from Step 4 **and**
your 4a analysis found no user-created code depending on anything the update
changed (and no global-dep bump with a user-created dependent) **and** you
authored no in-branch edits of your own (a mirror edit from 4a is merge work
even though `classify-merge` cannot see it; Step 1's rollback reverts are not,
as git made them or with a `both added` file taken at the target's version,
when `git diff <merge-sha> HEAD` is empty, or after a §7 catch-up the diff to
your tip before the first catch-up merge). **Otherwise run
the real gates**,
scoped to every file whose merged content differs from the target release; 4b's
suites run is their test gate, so select tests again only over what you commit
after it. The full rule, its scope, and the keep/revert disposition for fix
commits are in
`references/worker-review-gates.md`. If you believe the gates should not run,
or should run at another scope, in a situation the rule does not cover, that is
a `question` gate for the lead -- never a silent adaptation.

### 4d. Decide whether running agents need a restart

The apply restarts the services, never the agents: every chat and worker keeps
the harness process it had, which loaded its binary and some of its config
once, when it started. After a successful apply the lead restarts them all
(itself last) when the update changes what those processes loaded, and
otherwise only those whose mngr-written files the new mngr would rewrite.
**Whether all of them restart is decided by rule**; record the verdict and its
evidence in your report. The mechanical half is a command, run from the tree the live workspace
runs (`footprint-ranges`' `update_base`, the same base Step 4's update range
reads from) to `HEAD`, wherever 4c's fix commits left it. After a rolled-back
update that tree is the commit under Step 1's rollback reverts: the reverts,
and a merge made on top of them, already carry a release the running agents
never loaded:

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
`data/.tasks/update-self/skill-at-target/.agents/shared/references/worker-reporting.md` (`<TASK_FILE>` ->
`data/.tasks/update-self/task.md`).

Deliver the report **by hand**, not with that reference's `report` subcommand:
this flow runs cross-version, and the launcher in your checkout is whatever
release the workspace is still on, which may predate the subcommand. The
delivery is a copy either way, so write the file and place it yourself:

```bash
mkdir -p data/.tasks/update-self/reports
# write the frontmatter + body to data/.tasks/update-self/reports/report.md, then:
cp data/.tasks/update-self/reports/report.md "$LEAD_WORK_DIR/$FINISH_REPORT_PATH"
```

If `LEAD_WORK_DIR` is unset, copy to `$FINISH_REPORT_PATH` under the main
worktree of this same repo rather than ending the run with the report only in
yours.

Valid `name:` values:

- `question` (`type: gate`) -- three cases; say which in the first line.
  (a) A genuine, unresolvable merge conflict: the file, what each side did,
  the options. (b) The scope escape hatch of 4a (the impact analysis), 4b (a
  validation item), 4c (the review gates) or 4d (the agent-restart rule):
  which rule, its conditions as you read them, your situation, what you would
  do instead. (c) A
  **customization the update cannot keep** (the 4b verdict): what the user
  built, what the update does to it, the adaptation you attempted and why it
  failed, the before/after evidence (paths in your worktree), and the options.
  Only (c) reaches the user. Push and stop; resume on the lead's reply.
- `done` (`type: status`) -- merged, triaged, validated on `mngr/update-self`.
  The body gives the lead everything for the audit, the apply, and the results
  message:
  - **What's new** -- a digest of Step 5's file, release by release, and any
    `note`.
  - **Conflicts** -- each one and its resolution. For any side-pick, or claim
    that the kept side subsumes the other, list what the discarded side changed
    and where each change ended up, from the base-diff accounting of Step 2.
  - **Merged vs pulled-in** -- which change classes reconciled vs came in clean.
  - **Merge work per web surface** -- "none" or "nontrivial" (with a sentence
    on what was reconciled) for the system interface and each user web
    service; the lead attaches the rollback offer to each nontrivial one.
  - **Customization survival** -- each touched creation classified per 4b,
    with evidence paths for anything not plainly intact, and the scope-file
    evidence for the manifest apps: which carried local content and which
    the update reached.
  - **Built frontend bundles** -- when you built them, the absolute paths of
    all eight (`<your work_dir>/system/apps/system_interface/imbue/system_interface/static`,
    `<your work_dir>/system/apps/chat/imbue/chat/static`,
    `<your work_dir>/system/apps/getting_started/src/getting_started/static`,
    `<your work_dir>/system/apps/files/static`,
    `<your work_dir>/system/apps/routines/src/routines_app/static`,
    `<your work_dir>/system/apps/screen/src/screen/static`,
    `<your work_dir>/system/apps/style_guide/src/style_guide_app/static`, and
    `<your work_dir>/system/apps/onboarding_checklist/src/onboarding_checklist/static`); omit
    when you did not build.
  - **Impact analysis** -- what you checked and how, and any user-created app
    or skill depending on a changed file; or, when the 4a rule skipped it,
    the footprint evidence (`has_local_footprint: false` and the `local_only`
    paths).
  - **Dockerfile split** (if it merged) -- each hunk live-applicable or
    image-level. Version pins live in `setup_system.sh`, so a pin bump is a
    provisioner change, not a Dockerfile hunk. Mark each image-level hunk by
    whether a fresh image would give the user anything the applied workspace
    lacks:
    - **covered live** -- nothing: its effect already reaches the running
      container another way (the merged tree the image only copies in, an
      installer `setup_system.sh` runs from the repo on the apply's re-run, a
      removed install that nothing in the merged tree runs any more), or it
      only shapes the build itself (a layer-cache `COPY`). Say which.
    - **pending recreate** -- something: a base `FROM` change, a package or
      build-time path nothing outside the image build provides. Say what the
      running workspace lacks, or still has, until a recreate.
  - **Provisioning changes** and **global-dependency bumps** (if any) -- per
    `references/worker-provisioning-changes.md`: each classified
    live-applicable (naming the in-branch mirror edits you made) or
    rebuild-only, with the version delta; a user-created dependent of a pin
    bump is "applied live, unverified in the worktree; the lead checks it
    after the apply", with what your research turned up. Only a change whose
    absence would break the running workspace is a `stuck` report.
  - **Agent restarts** -- the 4d verdict, `needed` or `not needed`, with
    `agent-restart-verdict`'s output and any changed file you judged beyond
    it, and, when needed, one plain line naming what
    the restart picks up (for example "Claude Code 2.1.300" or "new pi command
    guards"); the lead passes that line to the restart. Add any change that
    reaches only newly created agents.
  - **Validation** -- **which branch of the 4b scope rule applied, with its
    evidence** (each item's condition and whether it held; on a clean pull
    with no footprint, that nothing ran and why), then the suites, boots and
    Playwright that did run, all passing, and any test that failed and then
    passed when rerun alone, here or after a 4c commit, as flaky; each
    failing test's attribution (caused by the update, or pre-existing); **which
    branch of the 4c rule
    applied, with its evidence** (the clean-pull skip's three conditions, or
    the gate run's kept/reverted fix commits -- or "gate ran clean" -- and the
    architecture-gate verdicts); any validation gap called out honestly. A
    report missing either record is incomplete and the lead sends it back.
- `stuck` (`type: status`) -- you could not reach a clean, validated merge, or
  you hit the provisioning escape hatch; one sentence on what blocked you and
  where the work stands. Never report `done` on a merge whose suites or boots
  fail.

## 7. Catch up when the lead's `HEAD` moved

The apply lands your branch only by fast-forward, so anything another chat
committed after you branched makes it refuse. When that happens the lead
replies asking you to catch up to its current `HEAD`. Your validated merge
stands: bring the workspace's new commits into your branch and validate only
what they change.

```bash
rm -f data/.tasks/update-self/catchup-impacted.txt
git merge --no-ff <the commit the lead named> -m "Catch up to the workspace's latest work (<its short sha>)"
```

Never give this merge, or anything else you commit, an `update-self:` subject:
the apply and `footprint-ranges` find this pass's merge by that prefix, and
your `update-self:` merge must stay on the branch's first-parent line, which
merging the lead's commit into your branch (not the other way round) keeps.

Resolve conflicts by Step 2's triage, with two differences. The commits coming
in are the workspace's own latest work, so where they and the update meet,
keep both. And the sides are swapped: `--ours` is your branch (the update)
and `--theirs` the workspace, so Step 2's "keep local" is `git checkout
--theirs` here. Regenerate a lockfile, never merge it, and do so whenever both
sides changed it even without a conflict. Conclude a conflicted merge with
`git commit --no-edit`, which keeps the subject the suites step finds it by.

Then validate the delta, scoped by the same rules as 4b but over
`$PRE..HEAD` only, where `$PRE` is your branch's tip before the catch-up
merge (that merge's first parent). Do not re-run 4b's recipe: its merged set
re-selects the whole pass, and its `git diff "$MERGE" HEAD` line would read
the workspace's commits as your edits.

- **Impact**: when the commits coming in add or change user-created code,
  check it against what the update changed (4a's steps 2 and 3), and list each
  impacted creation in `data/.tasks/update-self/catchup-impacted.txt`, one
  stand-in file per line, as 4b's `impacted-paths.txt` does.
- **Environment gate** when a manifest or lockfile changed in `$PRE..HEAD`.
- **Suites**: commit first, then run every printed line:

  ```bash
  PRE=$(git rev-parse "$(git log --first-parent --merges -1 --format=%H --fixed-strings \
      --grep "Catch up to the workspace's latest work")^1")
  { git diff --name-only --no-renames "$PRE" HEAD
    cat data/.tasks/update-self/catchup-impacted.txt 2>/dev/null; } \
      | sed '/^[[:space:]]*$/d' | sort -u > data/.tasks/update-self/catchup-paths.txt
  [ -s data/.tasks/update-self/catchup-paths.txt ] \
      && uv run --frozen --package app-manifest app-manifest select-tests \
          --diff-base "$PRE" \
          $(sed 's/^/--path /' data/.tasks/update-self/catchup-paths.txt)
  ```

  Handle a failing test as 4b does, except that the tree before your change,
  for attributing a failure, is the commit you merged (the catch-up merge's
  second parent), not `$MERGE^1`: a test that fails there was already failing
  in the workspace, and one absent there arrived with the update.
- **Isolated-service boots** for a service with a file both sides of the
  catch-up merge changed (your branch and the incoming commits, conflicted or
  auto-merged), as 4b boots its merged set, and for each service that carries
  local content of its own with a file in `catchup-impacted.txt`, as 4b boots
  what 4a found impacted. Any other service only the workspace changed is
  already live in that state.
- **Playwright** for a web surface with a file you resolved a conflict in, as
  4b drives it.
- **Bundles**: rebuild all three when you reported them and `$PRE..HEAD`
  touches what they are built from (`system/apps/system_interface/`,
  `system/apps/chat/`, `system/apps/getting_started/`,
  `system/libs/workspace_ui/`, `system/package.json`,
  `system/package-lock.json`).
- **Customization survival** for a creation the update touches (Step 4's scope
  files) whose files the incoming commits also change.
- **Review gates**: a conflict you resolved here is merge work, in 4c's scope.
  The catch-up merge itself is not an edit of yours.

Report `done` again with the full §6 body, brought up to date, and a
**Catch-up** section first: the commit you merged, the commits it brought in,
each conflict and its resolution, and which of the items above ran, with
their results.

## 8. Retry after the apply rolled back

When the lead's apply of your branch rolls back, the lead deals with the cause
(a loaded workspace, a registry it could not reach) and asks you to retry. The
workspace's `HEAD` now holds your branch, a `Roll back update apply` commit on
top of it, and whatever was committed since. Bring that in as §7 does (merge
the commit the lead named), then revert the rollback on your branch with Step
1's `pending-rollbacks` block, so the branch holds the update again on top of
the workspace's latest work.

Validate as §7 does, over `$PRE..HEAD`: the rollback and its revert cancel out,
so that range is the workspace's commits since your last `done`. Report `done`
again with §7's Catch-up section, naming the rollback you reverted.
