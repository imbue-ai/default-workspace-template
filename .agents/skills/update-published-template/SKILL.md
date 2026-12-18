---
name: update-published-template
description: Publishes the next version of a template this workspace already published, keeping everything made by hand in its repository. Use when the user asks to update, re-publish, revise or ship a new version (v2, v3, ...) of a template they published. Not for one app published on its own (publish-app).
metadata:
  author: imbue
---

# Update a published template

This produces the NEXT version of a template this workspace already
published: it re-cuts the workspace's changes since the last version onto the
published snapshot and moves the repo's `main` forward by exactly one commit.
Everything made by hand in the published repo stays as published: the
manifest's prose, the thumbnail, the adopters' "Adaptation history". A
background worker assembles the update in its own worktree; you run the
conversation, the GitHub side and the push.

One app published on its own (a repository with `app.toml` at its root) is
not a template: its next version is the `publish-app` skill's. Check which the
user means first: the `## Templates` section of `docs/VERSION_HISTORY.md` lists
the templates this workspace published, and
`uv run --no-sync app-install list` shows an app's `published_repo_url` when it
was published on its own.

## Standing rules

1. **Never regenerate.** An update builds on the PUBLISHED TIP, never on the
   base: the worker runs `build_update.py`, never `build_template.py`, and
   nothing resets to `BASE_REF`. A first-publish assembly would replace every
   hand-made file with a placeholder. If you cannot get the published tip,
   stop; never fall back to a rebuild.
2. **The live workspace is touched only to prepare and record.** Step 2
   fetches the published repo's objects into it and reads them, which changes
   no working tree. Step 5 commits your own pending work and writes the
   update's inputs under `data/.tasks/`. Step 10 records the version, after
   the push, and Step 11 closes out. From the worker's `done` report on,
   every command runs with cwd = `$WT` (the worker's worktree), and `$WT`'s
   tree is what gets pushed. Never merge the worker's branch (ignore
   `lead-proxy.md`'s default `done` handling here) or check it out in
   `/home/user/workspace`.
3. **Bootable or nothing.** Every version is the full bootable tree: the
   published snapshot with only the confirmed changes laid over it. When a step
   fails, read `.agents/shared/references/publishing-a-template/failures.md`:
   fix the real cause and retry the step, or stop and tell the user no update
   was published. Never a partial update, a file uploaded through the API, or a
   force-push over the published history.
4. **Two gates only the user can pass**: the scope gate (Step 4) before any
   assembly, and the final gate (Step 7) before the push. Each needs an
   explicit reply to THAT message: "update my template", the scope gate's
   approval and approving a GitHub permission do not carry over, and your own
   checks are verification, not confirmation. An update never changes the
   slug, the repo or its visibility.

Values carried through the flow; note each when you resolve it, since every
command runs in a fresh shell:

- `slug`, the repo `<owner>/<repo>`, the current version `n` and its source
  commit (Step 1); `PUBLISHED_TIP` and `PUBLISHED_BASE` (Step 2); the recipe
  (Step 3); `SOURCE_SHA` (Step 5); `$WT` (Step 6).
- `PT` and `PTM`, the publish tools, as
  `.agents/shared/references/publishing-a-template.md` defines them. Before
  the first tool, read that file: Steps 5, 6 and 8 to 11 follow its sections.

Two unrelated `v<n>` axes appear here: a template's own versions (v1, v2, ...)
count its publishes, while the manifest format is also called v2 (an older
format, v1, has no `template.toml`).

## Steps

1. Locate the published template
2. Fetch the published tip, and check it is as you left it
3. Read the recipe, and compute the delta
4. The scope gate -- ends the turn
5. Dispatch the update worker
6. Check the worker's result
7. The final gate -- ends the turn
8. GitHub access
9. Push and tag
10. Record it
11. Close out

## Step 1: Locate the published template

Read the ledger's heading for the slug and the version lines under it:

```bash
SLUG="<slug>"
SLUG="$SLUG" awk '
    $0 ~ "^### " ENVIRON["SLUG"] "  --  " { print; inside = 1; next }
    /^(## |### )/ { inside = 0 }
    inside' docs/VERSION_HISTORY.md
```

The heading `### <slug>  --  github.com/<owner>/<repo>` gives the repo; the
highest `v<k>` under it is the current version `n`; the 7-character sha ending
the newest line is the commit version `n` was cut from, the anchor of Step 3's
diff. Each heading is one repo: when the slug has several (published afresh
to another repo), the last is the newest, and you confirm with the user which
they mean.

When the slug has no heading at all (published from another workspace, before
the ledger recorded publishes, or the ledger was lost), read
`references/no-ledger-row.md` and follow it instead of guessing.

## Step 2: Fetch the published tip, and check it is as you left it

In `/home/user/workspace`, fetch the repo's `main`; a fetch adds objects and
changes no working tree. A public repo fetches anonymously
(`git fetch https://github.com/<owner>/<repo>.git main`). A private one fails
that with an auth error: fetch it through the latchkey gateway the way the
`connect-external-service` skill's latchkey guide shows ("Git operations on
GitHub"). That needs `github-git-read` (scope `github-git`): when the
permissions probe there shows it missing, file it as that guide's "Ask for
user permission" shows, and tell the user an approval is waiting in Imbue
Studio. Then:

```bash
PUBLISHED_TIP="$(git rev-parse FETCH_HEAD)"
```

Then read `references/checking-the-tip.md` and run its two checks: that the
tip is still the `v<n>` snapshot this workspace pushed, and that the published
repo does not carry this workspace's own history. Either finding stops the
update until the user decides.

## Step 3: Read the recipe, and compute the delta

Read the recipe out of the tip: `git show "$PUBLISHED_TIP:template.toml"`,
its `[recipe]` table (`include`, `data_include`, `exclude`,
`modification_rules`). Note `[environment]` and `[[lineage]]` too, which carry
through untouched unless the delta changes what the code needs installed. A
tip with no `template.toml` is the older format: read
`references/older-format.md`, which says where its recipe is and that this
update migrates it, a change you name at the scope gate.

Then the delta, from the repository root, source side only:

```bash
git diff --name-status --no-renames <v(n)-source-sha>..HEAD -- <include path> [<include path> ...] ':(exclude)docs/VERSION_HISTORY.md'
```

Drop any path the recipe excludes. A move into scope shows as an addition and a
move out as a deletion; review new paths at the scope gate, and leave out
private workspace history, including a copy of the ledger under another name.
NEVER diff the workspace against the published repo: the published tree had
personal data stripped and modifications applied, so that diff would re-add
exactly what the recipe removed.

Also compare `PUBLISHED_BASE` with the base the workspace is on now
(`python3 .agents/shared/scripts/agents_shared/resolve_template_base.py`). If
it moved, the template base advanced too: report it, but an update re-publishes
on the published base. Re-cutting on a newer base is a separate, larger
operation; offer it, defaulting to not doing it.

If the delta is empty and the base is unchanged, the published version is
current: tell the user and stop.

## Step 4: The scope gate

Send ONE message, in plain language:

- **what changed since v(n)**, as features and behavior, not a file list ("the
  sync bug fix and the new reminders column");
- **which of those changes go into the update**: the whole delta, a subset, or
  also a path that was not in the recipe (a scope change, which reopens the
  first publish's include-set judgement, the personal-data question included);
- **what will not change**: the recipe's exclusions still hold, the
  modifications re-apply, the thumbnail and prose stay as published unless the
  user asks, and the visibility stays as it is;
- **the new version number**, `v(n+1)`, the base note if any, and the format
  migration if Step 3 found the older format.

End your turn and wait for their explicit reply to this message.

## Step 5: Dispatch the update worker

Only after the user replied to Step 4. Per `launch-task`, the delegation is
one step in your timeline. Commit any pending work first (the launch refuses a
dirty tree; commit, never stash), then take the commit the update is cut from,
which Step 10 records:

```bash
SOURCE_SHA="$(git rev-parse HEAD)"
```

Hand the worker the tip as a bundle, so it stays offline, and the approved
changes as `--name-status` lines (`A`, `M` or `D`, a tab, the path; a newly
added path as `A`):

```bash
mkdir -p data/.tasks/launch-task/<slug>
git tag -f "_pub-tip-<slug>" "$PUBLISHED_TIP"
git bundle create data/.tasks/launch-task/<slug>/published-tip.bundle "_pub-tip-<slug>"
git tag -d "_pub-tip-<slug>"
# then write data/.tasks/launch-task/<slug>/delta.txt, one line per approved change
```

Write the task file, then launch and await the worker as the shared file's
"Launching the worker" says:

````bash
cat > data/.tasks/launch-task/<slug>/task.md << 'TASK_EOF'
---
finish_report_path: data/.tasks/launch-task/<slug>/reports/report.md
source_artifacts_dir: data/.tasks/launch-task/<slug>
---

# Task: Assemble v<n+1> of the "<title>" template

Before anything else, read `.agents/skills/update-published-template/references/update-worker.md`
in your checkout and follow it. Its first step replaces your checkout with the
published tip, so read it now.

- slug: <slug>
- repo: github.com/<owner>/<repo>
- PUBLISHED_TIP: <full sha>
- new version: v<n+1>
- what changed, for the Publication history: <one line>
- modification rules to re-apply: <each rule from the recipe>, or none
- new include paths or modification rules for the recipe: <each>, or none
- thumbnail: unchanged, or <the change the user asked for>
- format: v2, or "older format: migrate it"
TASK_EOF
````

Handle its gates per `.agents/shared/references/lead-proxy.md`.

## Step 6: Check the worker's result

On `done`, check the worker's tree as the shared file's "Checking the worker's
tree" says, with `<parent>` = `$PUBLISHED_TIP`: every path must be one the
user approved, the manifest files, or the ledger. Then confirm the update kept
what is made by hand: `git -C "$WT" diff "$PUBLISHED_TIP" HEAD -- template.md`
shows only the version bump and one new Publication-history entry, and
`template.svg` and the Adaptation history are untouched unless the user asked.
An older-format template the worker migrated has new manifest files instead:
check its `done` report for what moved, and note any superseded manifest it
could not link, for the final gate.

## Step 7: The final gate

With cwd = `$WT`, present ONCE, in plain language:

- a short recap of **what changed** in this version, and its number `v(n+1)`;
- the **modifications re-applied**, so the user can see their earlier removals
  still hold;
- the **thumbnail**: say it is unchanged, and embed it
  (`![<title> thumbnail](<WT>/template.svg)`) only if they asked to change it;
- the **visibility**, restated as unchanged;
- after a format migration, that the manifest moved to the current format, and
  any superseded manifest the worker could not link.

The update keeps every guarantee a first publish makes: bootable or nothing,
the hand-made content, one published commit, the visibility, the secret scan.
Name the ones this update touched.

End your turn and wait for their explicit go-ahead to THIS message. Apply any
edits they ask for in `$WT` under the shared file's "Editing the manifest", and
commit there before going on. If they abort, stop and leave the worker's work
in place.

## Step 8: GitHub access

Follow the shared file's "GitHub access" with `--need git-write`. The repo
exists, and this flow changes none of its settings, so it needs no other
grant.

## Step 9: Push and tag

Push as the shared file's "Pushing" says, with `--parent "$PUBLISHED_TIP"`,
`--repo "<owner>/<repo>"`, `--tag "template/<slug>/v<n+1>"` and:

```
--message "template: <slug> v<n+1>

Update of the <slug> template on top of the published v<n> snapshot; app-delta re-cut, recipe re-applied."
```

The published `main` advances by exactly one commit, so its merge-base with
every template built on it stays its base. The tag is the adopter-facing
version marker.

## Step 10: Record it

Only after the push succeeded; skip this entirely if it did not, or the user
aborted. Record the version as the shared file's "Recording the version" says,
with `--note "<one line: what changed>"` and Step 5's `SOURCE_SHA` (not the
workspace's HEAD now, nor anything from `$WT`). If Step 1 found no heading for
the slug, add `--version <n+1>`: with no entry to count from, the script would
otherwise record it as v1.

## Step 11: Close out

Close out as the shared file's "Closing out" says, and remove
`data/.tasks/launch-task/<slug>/published-tip.bundle` and `delta.txt`. No git
remote needs removing: the fetch and push name the URL. On a failed push, leave
the worker, `$WT` and the branch for a retry. Give the user the repo's URL and
the new version in your final message.
