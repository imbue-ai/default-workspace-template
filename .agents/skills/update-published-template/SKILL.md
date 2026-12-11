---
name: update-published-template
description: Create a NEW version of a template (a published snapshot of a whole workspace) this agent already published (v2, v3, ...), preserving all of the hand-crafted content in the published repo. Use when the user asks to update, re-publish, revise, or ship a new version of a template they previously published. For a new version of one app published on its own, use publish-app.
metadata:
  author: imbue
  exempt-checks: size
  exempt-reason: awaiting-restructure
---

# Update a published template

Version: v2 (templates flow). A template shares a whole workspace. One app
that was published on its own (a repository with `app.toml` at its root) is
not a template: its next version is the `publish-app` skill's, which handles
an app's first publish and every later one. Check which the user means
before going on: the ledger in `docs/VERSION_HISTORY.md` lists the templates
this workspace published, and `uv run --no-sync app-install list` shows an
app's `published_repo_url` when it was published on its own.

This is the PUBLISHER's re-publish path -- the
companion to `publish-template` (a template's first publish),
`use-template` (adopt someone else's), and `update-installed-template`
(pull a newer version of one you adopted). It produces the NEXT version of a
template THIS agent already published: it re-cuts the source workspace's
changes since the last version onto the published snapshot and fast-forwards
`main` by exactly one commit, leaving every hand-crafted thing in the published
repo (manifest prose, thumbnail, adopters' "Adaptation history")
exactly as published.

Like `publish-template`, this skill delegates the re-assembly to a
`launch-task` sub-agent worker (which builds the new snapshot in its own git
worktree), confirms with the user in chat at TWO gates, obtains GitHub access via
latchkey permissioning (never the `gh` CLI), and pushes -- directly from the
worker's worktree.

Two unrelated `v<n>` axes appear below -- the flow version (v2, the manifest
format) and a template's own publish count. See
`references/v1-to-v2-migration.md`.

> **THE ONE SAFETY REQUIREMENT ABOVE ALL OTHERS -- DO NOT REGENERATE, RE-ASSEMBLE
> FROM THE PUBLISHED TIP.** An update is NOT a fresh publish. The published repo
> already holds content that only exists because a human and an agent made it: the
> finished "What it is" / "How it works" / "Requirements"
> prose in `template.md`, the bespoke `template.svg`
> thumbnail, and the adopters' "Adaptation history". A naive re-run of
> `build_template.sh` RESETS to the raw `BASE_REF` and REGENERATES all of that
> from scratch (FILL-IN placeholders, the generic placeholder SVG, an empty
> adaptation history) -- it would DESTROY every one of those. **NEVER run `build_template.sh` for an update,
> and never reset the assembly worktree to `BASE_REF`.** The update worker resets
> to the PUBLISHED TIP's tree (fetched from the repo) and overlays ONLY the
> user-confirmed changed paths on top of it, so everything hand-crafted survives
> untouched and only the app/feature changes advance. If you cannot get the
> published tip, STOP -- do not fall back to a from-`BASE_REF` rebuild.

> **CWD INVARIANT -- where each step runs.** The source agent's live checkout at
> `/home/user/workspace` is touched in exactly two read-only ways and one write:
> - §2 does a **read-only object fetch** of the published repo into `/home/user/workspace`'s
>   object store and reads the delta with `git diff`/`git show`. A fetch adds
>   objects; it NEVER changes `/home/user/workspace`'s working tree or branch. This is safe, and
>   is the same read-only fetch `use-template` §1 uses.
> - Everything from §3's worker `done` through §7's push runs with **cwd = `$WT`**
>   (the worker's worktree), NEVER `/home/user/workspace`. There is no merge-back: `$WT`'s tree,
>   built by the worker on top of the fetched published tip, IS what gets pushed,
>   as-is, from `$WT`. IGNORE `lead-proxy.md`'s default `done -> merge the
>   worker's branch` handling -- as in `publish-template`, merging the assembly
>   branch into `/home/user/workspace` is forbidden (it once reset a live agent's tree to an old
>   base). Do not reintroduce a merge, a `git checkout mngr/<slug>` in `/home/user/workspace`, or
>   any step that mutates `/home/user/workspace`'s tree after assembly.
> - **The ONE sanctioned write to `/home/user/workspace`: §8, the version-history entry.** After
>   the push SUCCEEDS, `/home/user/workspace` gets exactly one write -- appending the v(n+1)
>   entry to `docs/VERSION_HISTORY.md` and committing that single file on the branch
>   `/home/user/workspace` is already on (`git add docs/VERSION_HISTORY.md` + `git commit`, NEVER a
>   merge, checkout, reset, or `git add -A`). If the push did not happen, it does
>   not run at all.

> **A TEMPLATE MUST STAY BOOTABLE -- NEVER PUBLISH A PARTIAL OR BROKEN
> UPDATE.** Every published version, including this one, must be the FULL bootable
> tree: the published snapshot with only the confirmed app/feature changes laid
> over it. If the fetch (§2), re-assembly (§3), the secret scan or boot check
> (§4), the chat confirmation or GitHub auth (§5-§7), or the push (§7) fails for
> ANY reason, do NOT invent an alternate mechanism -- no `gh api` file uploads, no
> hand-assembled subset, no force-push over the published history. Diagnose and
> fix the real blocker and retry the documented step, or STOP and tell the user
> plainly what failed and that you did not publish an update. A broken or partial
> "update" is strictly worse than leaving the existing published version alone.

## Contents

- Shared conventions
- 1. Locate the published template
- 2. Fetch the published tip, verify it, compute the delta, and run the scope gate
- 3. Delegate the re-assembly to a launch-task worker
- 4. What the worker guarantees (guard rails)
- 5. Confirm the update in chat (final gate)
- 6. Ensure GitHub push access (latchkey -- not the gh CLI)
- 7. Push v(n+1) and tag it
- 8. Record the v(n+1) entry in the ledger (ONLY after the push succeeded)
- 9. Close out
- Invariants preserved (call them out)

## Shared conventions

- **The ledger** is `docs/VERSION_HISTORY.md`. Its `## Templates` section is
  where a publish or update is recorded, by `publish-template`'s
  `record_publish.py`; §1 reads it and §8 appends to it.
- **`PT=/home/user/workspace/.agents/skills/publish-template/scripts`** and
  **`PTM=/home/user/workspace/.agents/skills/publish-template/python/publish_template_skill`**
  -- the publish tools this flow shares. Always run them from the live workspace's
  copy; the copies in `$WT` are the published tip's. The `PTM` tools run in the
  live workspace's environment (`uv run --no-sync --project /home/user/workspace`),
  so they work from `$WT` too. Like `$WT`, `PUBLISHED_TIP` and
  `SOURCE_SHA`, they are values to note, not shell state: every command runs in a
  fresh shell, so set the ones a command uses at its start.
- **`$WT` -- the worker's worktree.** `mngr create` places worker worktrees under
  `/home/user/worktrees/<name>-<uuid>/`; the path cannot be guessed -- resolve it from
  the worker's `done` report per §3. Everything after re-assembly runs with cwd =
  `$WT`.
- **The published tip.** The current `main` of the published repo -- the tree the
  update is built ON TOP of, and the parent of the one new commit. Fetched in §2
  and handed to the worker (§3).
- **The recipe** lives in the published `template.toml`'s `[recipe]` table
  (`include` / `data_include` / `exclude` / `modification_rules`) -- or, on a v1
  tip, the markdown's `## Recipe` block. It, not a repo-vs-repo diff, defines
  how the template derives from its source; an update re-runs it.
- **Slug / repo-name rules** are identical to `publish-template`'s (match
  `^[A-Za-z0-9._-]+$`, no leading `-`); an update never changes the slug or repo.

## 1. Locate the published template

Read the ledger's `## Templates` section for the target slug's heading
`### <slug>  --  <repo-url>` and the version lines under it:

```bash
SLUG="<slug>"
SLUG="$SLUG" awk '
    $0 ~ "^### " ENVIRON["SLUG"] "  --  " { print; inside = 1; next }
    /^(## |### )/ { inside = 0 }
    inside' docs/VERSION_HISTORY.md
```

From that block extract:

- **repo URL** -- from the `### <slug>  --  <repo-url>` heading (`github.com/<owner>/<repo>`);
- **current version `n`** -- the highest `v<k>` among the lines (the newest);
- **the source sha version `n` was cut from** -- the 7-char sha ending the newest
  `v<n>` line. This is the **anchor** for the "what changed since" diff.

Each heading is one repo. If the slug has more than one (it was published afresh
to another repo), the last heading is the newest publish; confirm with the user
which repo they mean, and read only that heading's lines.

**If there is no row for this slug** (the template was published before this
feature existed, from another workspace, or the ledger was lost): do not guess.
Ask the user for the published repo's URL and confirm the slug, then reconstruct
a minimal anchor -- since there is no recorded source sha, §2's forward diff is
not computable, so instead fetch the published tip (§2) and treat its recipe as
the whole scope, asking the user which current paths they want refreshed. Note
plainly that without a recorded anchor you cannot show a precise "since v(n)"
delta, only the full current state of the recipe's paths.

## 2. Fetch the published tip, verify it, compute the delta, and run the scope gate

**cwd = `/home/user/workspace` for this section** (read-only fetch + `git diff`; nothing in
`/home/user/workspace`'s working tree changes).

**2a. Get read access and fetch the published tip.** Route git through the
latchkey gateway exactly as `use-template` §1 does for a private fetch (the
`github-git` / `github-git-read` permission; initiate it yourself via a latchkey
permission request per the `connect-external-service` skill
if the `permissions/self` probe shows it missing, and tell the user an approval is
waiting in Imbue Studio). A public repo may
fetch anonymously.

```bash
git -c "http.extraHeader=X-Latchkey-Gateway-Password: $LATCHKEY_GATEWAY_PASSWORD" \
    ${LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE:+-c "http.extraHeader=X-Latchkey-Gateway-Permissions-Override: $LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"} \
    fetch "$LATCHKEY_GATEWAY/gateway/https://github.com/<owner>/<repo>.git" main
PUBLISHED_TIP="$(git rev-parse FETCH_HEAD)"
```

**2b. Verify the published repo is where we last left it (out-of-band-divergence
check).** The published tree should still be the clean v(n) snapshot this agent
pushed. Read the manifest at the tip and confirm its front-matter `version:`
equals `v<n>` (the ledger's current version), and that the tip is a single
template snapshot on a template base (`git rev-list --count "$PUBLISHED_TIP"`
> 1, and its subject begins `template:`):

```bash
git show "$PUBLISHED_TIP:template.md" | sed -n '1,20p'   # inspect: version: v<n>?
```

If the published manifest's version is HIGHER than the ledger's `n` (someone
published a newer version out of band), or the tip carries foreign commits an
adopter pushed (its subject is not an `template:` snapshot, or unexpected
paths changed), **STOP and surface it to the user** -- do not overwrite an
out-of-band change. Reconcile first (re-read the ledger, or re-anchor on the
actual published version) before any update. (The shipped ledger records the
source sha, not the published snapshot sha, so this version-and-shape check is
the integrity gate in place of a recorded-snapshot-sha comparison.)

Then confirm the published repo does not carry this agent's own history. A
template published on the wrong base -- an `update-self:` merge commit instead of
its upstream parent -- shipped everything the agent had built before that update,
in its tree and in its history. The published base is the newest commit under
the `template:` snapshots, and it must not descend from this workspace's own
`Initial workspace commit` (being that commit is fine). `--origin` resolves that
marker, and takes the NEWEST for the reason the script documents: an agent created
from a published template also carries the source agent's marker further down,
and a correct base descends from that one:

```bash
PUBLISHED_BASE="$(git log --first-parent --format='%H %s' "$PUBLISHED_TIP" \
    | awk '$2 != "template:" {print $1; exit}')"
INITIAL="$(python3 .agents/shared/scripts/agents_shared/resolve_template_base.py --origin)"
if [ -z "$PUBLISHED_BASE" ]; then
    echo "NO BASE"
elif [ -n "$INITIAL" ] && [ "$INITIAL" != "$PUBLISHED_BASE" ] \
    && git merge-base --is-ancestor "$INITIAL" "$PUBLISHED_BASE"; then
    echo "CONTAINS $INITIAL"
fi
```

A clean published repo prints nothing and exits 0; read the output, not the exit
code. `NO BASE` means the tip is `template:` snapshots all the way down -- a
parentless publish that `push_snapshot.py` cannot make -- and the
question cannot be answered at all, so STOP and surface that rather than
reading it as clean.

If it prints `CONTAINS`, **STOP and tell the user plainly**: the published repo
contains this workspace's own commits (other apps and anything else committed
before its base), and an update cannot remove them -- a new commit on top leaves
the history in place. The remedy is theirs to choose: make the repo private or
delete it, then publish afresh with `publish-template`. Do not update,
force-push, or rewrite the repo yourself.

**2c. Read the recipe** out of the fetched tip -- the `include` /
`data_include` paths, the `exclude` list, and the `modification_rules`. These are
the update's inputs: the paths whose changes are eligible, and the rules to
re-apply.

- **v2 tip** (`template.toml` present): read the `[recipe]` table. Also note
  `[environment]` and `[[lineage]]`, which carry through the update untouched
  unless the delta changes what the code needs installed.
- **v1 tip** (no TOML): read the markdown's `## Recipe` block and migrate the
  template to v2 as part of this update -- `references/v1-to-v2-migration.md`
  has exactly what that moves. Not optional, but it IS a user-visible change to
  their repo, so state it at §2e's scope gate rather than doing it silently.

**2d. Compute the forward delta -- source side only.** Diff the recorded v(n)
source sha against the current workspace HEAD. Detect renames across the full tree
before narrowing to the recipe so both names of a move across its boundary are visible:

```bash
git diff --name-status --find-renames --find-copies-harder <v(n)-source-sha>..HEAD
```

Discard `docs/VERSION_HISTORY.md` and both sides of any rename or copy involving
it, including for newly proposed paths. If Git reports a ledger move as a
deletion and an addition, identify and discard the moved ledger too.

For the remaining paths, split each rename into a deletion at its source and
an addition at its destination. A copy adds only its destination. Filter each
resulting path against the recipe independently, so a move out of an included
directory offers only the deletion and a move into it offers only the addition.

This is the **forward** delta -- only what changed in the source workspace since
v(n). NEVER diff the workspace against the published repo: the published tree has
had personal data stripped and modifications applied, so a workspace-vs-published
diff would try to re-add exactly the things the recipe deliberately removed. Also
note the **base delta**: compare the published base (`PUBLISHED_BASE` from 2b)
against the current resolved base
(`python3 .agents/shared/scripts/agents_shared/resolve_template_base.py`, as in `publish-template`'s step 2).
If `BASE_REF` moved, the template substrate advanced too -- report it, but an
app-delta update re-publishes on the existing published base; re-cutting on a
newer base is a separate, larger operation (surface it as an option, default to
not doing it).

**If the delta is empty and the base is unchanged**, the published version is
already current -- tell the user so and STOP. There is nothing to update.

**2e. The scope gate (hard gate -- confirm BEFORE any re-assembly).** Send ONE
message, in plain language:

- **what changed since v(n)** -- described as features/behavior, not a raw file
  list ("the sync bug fix and the new reminders column");
- **which of those changes will go into the update** -- the user may take the
  whole delta, a subset, or ALSO fold in a newly-created path that was not in the
  original recipe (adding a new path is a scope change to the recipe -- it
  re-opens the same include-set judgment `publish-template`'s scope gate makes, including
  the personal-data question for any data it carries);
- **what will NOT change** -- the recipe's existing exclusions still hold (they
  stay excluded even though they still exist in the workspace), the modifications
  re-apply, the thumbnail and prose stay as published unless the user asks, and
  visibility is unchanged;
- **the new version number** it will become (`v(n+1)`), and the base-delta note if
  any.

Then STOP your turn and WAIT for the user's explicit reply TO THIS message. The
user's "update my <slug>" request is NOT the go-ahead. Never declare scope
"confirmed" that the user has not answered.

## 3. Delegate the re-assembly to a launch-task worker

Do NOT dispatch until the user has replied to §2e. This is the "background agent"
that implements the update: a `launch-task` sub-agent on its own worktree
(`mngr/<slug>`). Per `launch-task`, the whole delegation is ONE step in your
timeline.

**There is no `build_template.sh --update` mode** -- the assembly script only
knows how to reset to `BASE_REF` and regenerate everything, which is exactly what
an update must NOT do. So the worker performs the re-assembly with explicit git
steps (mirroring `build_template.sh`'s mechanics -- stage-before-reset,
`read-tree`/`clean`, `rsync` overlay, hard secret scan, boot smoke-check, single
`commit-tree`) but with the reset target and the overlay set changed.

**3a. Hand the worker the published tip while keeping it OFFLINE.** The worker
must assemble from the published tip's tree, but -- like `build_template.sh` --
it does no network fetch itself. Bundle the tip you already fetched in §2 and
stage it into the worker via `launch-task`'s `source_artifacts_dir` mechanism (a
gitignored file pushed into the worker's worktree):

```bash
mkdir -p data/.tasks/launch-task/<slug>
git tag -f "_pub-tip-<slug>" "$PUBLISHED_TIP"
git bundle create data/.tasks/launch-task/<slug>/published-tip.bundle "_pub-tip-<slug>"
git tag -d "_pub-tip-<slug>"
```

Doing the fetch + integrity check in the lead (§2, in chat) and handing the tip
over as a frozen bundle is deliberate: it keeps the worker offline (matching
`build_template.sh`'s no-fetch invariant), keeps all user-facing GitHub auth
in the lead (matching `publish-template`), and lets divergence (§2b) be
surfaced in chat rather than discovered deep inside the worker.

**3b. Commit pending `/home/user/workspace` work, then write the task file and launch.** (`mngr
create` refuses a dirty tree; commit -- never stash.) Substitute the real values:
the slug, repo URL, `PUBLISHED_TIP` sha, the user-confirmed changed paths as a
`--name-status` delta (added / modified / deleted, scoped to what the user
approved in §2e, plus any newly-added path), the `exclude` list and
`modification_rules` from §2c, the new version `v(n+1)`, and a one-line
description of what changed for the changelog entry.

Once the tree is committed, and before launching, capture the commit the worker
is cut from -- §8 records it as the anchor the next update diffs from, so take it
now, before the workspace moves on:

```bash
SOURCE_SHA="$(git rev-parse HEAD)"
```

Set `source_artifacts_dir: data/.tasks/launch-task/<slug>` in the task frontmatter so
the bundle is pushed to the worker. The task body directs the worker to:

1. **Parse the frontmatter FIRST** (`LEAD_AGENT` / `LEAD_WORK_DIR` /
   `FINISH_REPORT_PATH`) per `.agents/shared/references/worker-reporting.md`,
   from the exact task-file path `data/.tasks/launch-task/<slug>/task.md` --
   before any reset that could remove the task file, and set
   `LEAD_ROOT="${LEAD_WORK_DIR:-$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")}"`
   and `PT="$LEAD_ROOT/.agents/skills/publish-template/scripts"`
   -- the publishing workspace's copy of the shared tools, used in every step
   below. Note these values: every command runs in a fresh shell and the reset
   removes the task file, so set the ones a command uses at its start. Deliver
   the report itself by hand at the end, as `publish-template`'s
   `references/assembly-worker.md` does and for the same reason: the reset leaves
   your checkout at the published tip, whose launcher may predate the `report`
   subcommand.
2. **Load the published tip from the bundle** and confirm it matches the expected
   sha (objects only; no network):
   ```bash
   git fetch data/.tasks/launch-task/<slug>/published-tip.bundle "refs/tags/_pub-tip-<slug>:refs/tags/_pub-tip-<slug>"
   test "$(git rev-parse refs/tags/_pub-tip-<slug>)" = "<PUBLISHED_TIP>"   # abort if not
   ```
3. **Stage the approved changed paths BEFORE resetting** (the reset removes the
   current-source versions from the worktree, exactly as `build_template.sh`
   stages includes first): `rsync -aR` every ADDED/MODIFIED approved path (from
   the current-HEAD checkout) into a stage dir. Enumerate individual files even
   when the user approved a whole directory. Use the individual additions and
   deletions approved after §2d's filtering. Record the DELETED approved paths
   as a list.
4. **Reset the worktree to the PUBLISHED TIP -- never `BASE_REF`.** Confirm you
   are in the throwaway worktree before you run it. `clean -fdxq` deletes
   untracked AND gitignored files, so these two lines in the live workspace
   destroy `data/`, `.mngr/`, and the secrets. `build_template.sh` refuses that
   outright; here nothing does, so make the check explicit:
   ```bash
   # Must print a path under .git/worktrees/. If it does not, you are in the
   # live workspace or a main clone -- STOP, do not run the reset.
   git rev-parse --absolute-git-dir
   git read-tree -u --reset "<PUBLISHED_TIP>"
   git clean -fdxq
   ```
   This is the line that preserves every hand-crafted thing: the manifest prose,
   the "## Recipe", the thumbnail SVG, and the adopters'
   "Adaptation history" are all present in the published tip and are now the
   working tree.
5. **Apply the approved delta on top of the published tip, and nothing else.**
   Overlay the staged added/modified paths (`rsync -a "$STAGE/" "$REPO/"`,
   root-to-root -- the trailing slash matters, never a nesting copy), and `rm` the
   recorded deleted paths from the tree. Do NOT touch any path outside the
   approved set. Then re-apply the recipe: skip anything under an `exclude` entry,
   and re-apply each `modification_rule` to the freshly-overlaid content (the
   overlay re-introduces the source's real value -- e.g. a hardcoded channel -- so
   the rule must re-generalize it, exactly as at first publish; the rules are
   stored as rules, not values, precisely so they can be replayed here).
6. **Re-run the hard secret scan over every overlaid/modified path** -- a secret
   introduced in the source since v(n) can ride in on an updated path just as at
   first publish:
   ```bash
   bash "$PT/scan_secrets.sh" "$STAGE"
   ```
   Any finding, scanner error, or missing scanner -> fix or report `stuck`; never
   commit around it. This stays the authoritative, hard-failing blocker.
   Front matter is YAML: double-quote any value containing a `"`, a `: `, or a
   leading `#`/`&`/`*`/`%`, escaping inner quotes -- matching what
   `build_template.sh` emits, or validation fails.

7. **Give the snapshot its empty starter ledger.** Run the publishing workspace's
   writer in the worker's throwaway worktree after the overlay and scan. It also
   restores the file on tips published without a starter:
   ```bash
   git add -A
   uv run --no-sync --project "$LEAD_ROOT" "$PT/../python/publish_template_skill/snapshot_ledger.py" . "$(git write-tree)"
   git add -f -- docs/VERSION_HISTORY.md
   ```

   **Update the manifest -- append only, never regenerate.** Bump the version
   to `v(n+1)` in BOTH `template.md`'s front matter and `template.toml`'s
   `[template].version`; add any newly-approved include path or
   `modification_rule` to the TOML's `[recipe]`; update `[environment]` only if
   the delta changes what the code needs installed. Append ONE entry to the END
   of `template.md`'s "## Publication history" section:
   `### v(n+1) (YYYY-MM-DD) -- <one line: what changed since v(n)>` (today's
   date). Newest last; NEVER rewrite an earlier Publication-history entry, and
   NEVER write into "Adaptation history" (that is the adopters' log). Leave the
   thumbnail as published unless the lead's task says the user wants it changed.
8. **Boot smoke-check** the result -- validate `system/supervisord.conf` via the
   supervisor lib (`ServerOptions().realize()` / `process_config()`), NEVER
   `supervisord -t` (which launches the daemon), the same method
   `build_template.sh` step 9 uses. Like step 9, a clean parse is not enough:
   `configroot.supervisord.process_group_configs` must be non-empty, since every
   program lives in a `supervisord.conf.d` drop-in and an `[include]` glob that
   matches nothing yields a valid config with no services. If it fails, report
   `stuck`. Then run the gate, which must exit 0: it catches a markdown/TOML
   disagreement introduced by the version bump, a reintroduced FILL-IN block or
   placeholder thumbnail, an unsafe thumbnail, and an apt package that no longer
   resolves in the pinned mirror:
   ```bash
   uv run --no-project --with 'pydantic>=2' python "$PT/validate_template.py" .
   ```
9. **Mint ONE clean commit parented on the published tip:**
   ```bash
   git add -A
   SNAPSHOT_COMMIT="$(git commit-tree "$(git write-tree)" -p "<PUBLISHED_TIP>" -m "template: <slug> v(n+1)

   Update of the <slug> template on top of the published v(n) snapshot; app-delta re-cut, recipe re-applied.")"
   git merge-base --is-ancestor "<PUBLISHED_TIP>" "$SNAPSHOT_COMMIT"   # must pass
   test "$(git rev-list --count "$SNAPSHOT_COMMIT")" -gt 1              # must pass
   git reset --soft "$SNAPSHOT_COMMIT"
   ```
   Parenting on the published tip -- which itself descends from `BASE_REF` -- means
   the published `main` advances by EXACTLY ONE commit, `merge-base(template,
   tip)` stays `BASE_REF` (composability preserved), and the mint is a single
   atomic post-cleanup snapshot: no pre-scan / pre-generalization state ever
   exists as its own commit.
10. **Report `done`** with the worktree's absolute path and the branch
    `mngr/<slug>` -- the lead pushes from there. `git status` must be clean.

Launch the worker and background-await its report exactly as `publish-template`'s
step 3 / `launch-task` §2-§4 do. Handle the report per `lead-proxy.md` with the
same override: on `done`, do NOT merge `mngr/<slug>`; resolve `$WT` and re-run the
gate yourself (`uv run --no-project --with 'pydantic>=2' python
"$PT/validate_template.py" "$WT"`), then proceed to §5 with cwd = `$WT`. On
`stuck`, surface the reason and stop (or fix the input and relaunch); publish
nothing.

## 4. What the worker guarantees (guard rails)

The worker reports `done` only when: the tree is the published tip plus exactly
the approved delta (nothing hand-crafted regenerated), the secret scan passed over
every overlaid/modified path, the boot smoke-check passed, the manifest's
Publication history gained exactly one new `v(n+1)` entry (earlier entries and
Adaptation history untouched), and the single snapshot commit is parented on the
published tip. A `stuck` report maps to the same causes as
`publish-template`'s `references/failures.md` (secret scan, boot check) plus: bundle sha mismatch, or
the published tip could not be loaded -- all "fix the input and relaunch", never
"publish something smaller".

## 5. Confirm the update in chat (final gate)

**cwd = `$WT`.** This is the second hard gate. An update publishes NEW content to
the user's account, so no earlier approval carries over -- not the §2e scope gate,
not the GitHub permission approval. Present the proposal ONCE, in plain language:

- a short recap of **what changed** in this version (the confirmed delta), and the
  **new version number** `v(n+1)`;
- the **modifications re-applied** (so the user can verify their earlier removals
  still hold in the new version);
- the **thumbnail** -- state it is unchanged from the published version, and embed
  it only if the user asked to change it (`![<title> thumbnail]($WT/template.svg)`);
- the **visibility is unchanged** -- an update never changes it. Restate it so the
  user sees it is not silently flipping.

Then END YOUR TURN and WAIT for the user's explicit go-ahead TO THIS message.
Your own gate checks are verification, not confirmation. If the user asks for
edits (e.g. a thumbnail tweak or a Publication-history wording change), apply them
in `$WT` -- keeping the inert-SVG rules in `publish-template`'s
`references/assembly-worker.md` -- and
commit in `$WT` before §7. If the user aborts, stop and leave the assembled
commit intact.

## 6. Ensure GitHub push access (latchkey -- not the gh CLI)

You already have `github-git-read` from §2a; the push needs `github-git-write`.
No `github-rest-api` grant is needed -- the repo exists, and this flow neither
creates it nor changes its settings.

```bash
uv run --no-sync --project /home/user/workspace "$PTM/github_access.py" check --need git-write
```

If it is NOT permitted, file the request yourself, as the only command in its
tool call (the chat builds the approval card from it), then tell the user an
approval is waiting in Imbue Studio and wait in the background. If it is
UNKNOWN, file nothing: when the reason says the desktop is unreachable, ask them
to open their Imbue Studio app and check again; for any other reason, follow
`publish-template`'s `references/failures.md`.

```bash
latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \
    -H 'Content-Type: application/json' -H 'X-Latchkey-Device: *' \
    -d '{"agent_id": "'"${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"'", "type": "predefined", "payload": {"scope": "github-git", "permissions": ["github-git-write"]}, "rationale": "Push the new version of your template to its repo."}'
```

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the GitHub approval" --waiter -- \
    uv run --no-sync --project /home/user/workspace "$PTM/github_access.py" wait --need git-write
```

Never fall back to a token-in-URL push.

## 7. Push v(n+1) and tag it

**cwd = `$WT`.** This publishes the update:

```bash
uv run --no-sync --project /home/user/workspace "$PTM/push_snapshot.py" \
    --worktree "$WT" --parent "<PUBLISHED_TIP>" --repo "<owner>/<repo>" \
    --tag "template/<slug>/v(n+1)" \
    --message "template: <slug> v(n+1)

Update of the <slug> template on top of the published v(n) snapshot; app-delta re-cut, recipe re-applied."
```

It runs the pre-push gate, mints one commit from `$WT`'s final tree parented on
the published tip, and pushes it as a fast-forward, so `main` advances by exactly
one commit and `merge-base(template, tip)` stays `BASE_REF`. It never forces: a
rejection because `main` moved since §2b means someone pushed out of band -- STOP
and surface it. The `template/<slug>/v<n>` tag is the durable, adopter-facing
version marker (a first publish has none, so in practice the first update creates
one); a failed tag push is a follow-up, not a failed update. Every other failure
is in `publish-template`'s `references/failures.md`.

## 8. Record the v(n+1) entry in the ledger (ONLY after the push succeeded)

The single sanctioned write back to `/home/user/workspace` -- read the CWD-INVARIANT
callout at the top before running it. If the push failed or the user aborted,
SKIP this entirely: an update that did not publish is never recorded.

```bash
uv run --no-sync --project /home/user/workspace "$PTM/record_publish.py" --workspace /home/user/workspace --slug <slug> \
    --repo-url "github.com/<owner>/<repo>" --note "<one line: what changed>" \
    --source-sha "$SOURCE_SHA"
```

`SOURCE_SHA` is the workspace commit this update was cut from, captured in §3b
(not the workspace's HEAD now, which may have moved on; not `BASE_REF`, not the
published tip, nothing from `$WT`). The script computes `v(n+1)` itself,
appends it under the slug's heading, and commits that one file; recording the
same note at the same sha again changes nothing. If §1 found no row for this
slug, add `--version <n+1>` (the version you just pushed and tagged): with no
entry to count from, the script would otherwise record it as v1. If it reports a failed commit,
the update IS published -- say so, and commit the file rather than re-pushing.

## 9. Close out

On a successful push, clean up per `launch-task`: the worker can be destroyed now
(`create_worker.py destroy --name <slug>`), and the local `mngr/<slug>` branch can
go (the snapshot commit lives on the remote; the branch's intermediate commits
were never pushed). Remove the bundle file
(`data/.tasks/launch-task/<slug>/published-tip.bundle`). No git remote cleanup is
needed -- §2a/§7 fetch and push explicit URLs and add no named remote.

If the push failed and you are stopping, leave the worker, `$WT`, and the branch
intact for a retry. Report the updated repo URL and new version to the user in
your final message.

## Invariants preserved (call them out)

An update keeps every guarantee a first publish makes -- bootable-or-nothing,
the user's hand-crafted content preserved, one atomic post-cleanup commit,
private-by-default with visibility unchanged, the hard secret scan, and both
chat gates. `references/invariants.md` states each one and what specifically
would break it; read it before the push and name the relevant ones to the user.
