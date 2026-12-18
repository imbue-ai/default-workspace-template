# Assembling a template update (the background worker's guide)

You are the worker `update-published-template` dispatched. Your task file
names the template (`slug`, `repo`), the `PUBLISHED_TIP` to build on, the new
version, the line for the Publication history, the modification rules to
re-apply, any new recipe entries, the thumbnail change if any, and the
manifest format. The published tip and the approved changes are in
`data/.tasks/launch-task/<slug>/` (`published-tip.bundle`, `delta.txt`). Do all
of this in one run, with no back-and-forth unless you are genuinely stuck.

Never regenerate anything: what the published repo holds by hand (the
manifest's prose, the thumbnail, the adopters' "Adaptation history") only
exists there. Never run `build_template.py`, and never reset to a template
base.

## Steps

1. Assemble the update
2. Re-apply the modification rules
3. Update the manifest
4. Commit, check, report

Step 1 resets your checkout to the published tip and deletes everything
gitignored, your task file included. So first, from your worktree root:

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py data/.tasks/launch-task/<slug>/task.md)"
LEAD_WORKTREE="${LEAD_WORK_DIR:-$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")}"
PT="$LEAD_WORKTREE/.agents/skills/publish-template/scripts"
PTM="$LEAD_WORKTREE/.agents/skills/publish-template/python/publish_template_skill"
echo "PT=$PT PTM=$PTM LEAD_WORKTREE=$LEAD_WORKTREE FINISH_REPORT_PATH=$FINISH_REPORT_PATH"
```

`$PT` and `$PTM` are the publishing workspace's copy of the publish tools; use
them for every tool. Note the four values: every command runs in a fresh shell,
and after Step 1 the task file is gone, so set the ones a command uses at its
start. After Step 1, re-read this guide at
`$LEAD_WORKTREE/.agents/skills/update-published-template/references/update-worker.md`.

## Step 1: Assemble the update

From your worktree root, in the publishing workspace's environment:

```bash
uv run --no-sync --project "$LEAD_WORKTREE" "$PTM/build_update.py" \
    --slug <slug> --published-tip <PUBLISHED_TIP> \
    --bundle data/.tasks/launch-task/<slug>/published-tip.bundle \
    --delta data/.tasks/launch-task/<slug>/delta.txt
```

It loads the tip from the bundle (no network), stages the approved paths,
resets your checkout to the tip, lays the changes over it, runs the hard secret
scan over them, checks every shared reference a published skill follows
ships, and on a tip with a `template.toml` rewrites its `[base]`. It restores
the empty version history, checks the tree boots, and commits on the tip. Every hand-made file is then as
published. On any non-zero exit, report `stuck` with the exit code and stderr
verbatim; never retry with different arguments or do any of it by hand.

## Step 2: Re-apply the modification rules

The overlay brought back the workspace's real values (a hardcoded channel,
say): re-apply each modification rule from the task file so the published copy
generalizes them again, exactly as at first publish. Then re-scan every file
you changed:

```bash
bash "$PT/scan_secrets.sh" <each modified file>
```

Any finding, scanner error or missing scanner: fix it or report `stuck`; never
commit around it.

## Step 3: Update the manifest

When the task file says `older format: migrate it`, first read
`update-worker/v1-to-v2-migration.md` beside this guide, in the publishing
workspace's copy
(`$LEAD_WORKTREE/.agents/skills/update-published-template/references/`), and
migrate the manifest as it says.

Before you edit the manifest, read
`$LEAD_WORKTREE/.agents/shared/references/publishing-a-template.md`, "Editing the
manifest". Then, appending and never regenerating:

- bump the version to `v<n+1>` in BOTH `template.md`'s front matter and
  `template.toml`'s `[template].version`;
- add each new include path or modification rule the task names to
  `[recipe]`;
- change `[environment]` only if the delta changes what the code needs
  installed;
- append ONE entry at the END of `template.md`'s "Publication history":
  `### v<n+1> (YYYY-MM-DD) -- <the task's line>`, today's date. Never rewrite
  an earlier entry;
- change the thumbnail only as the task file says.

## Step 4: Commit, check, report

Commit everything on your branch (`mngr/<slug>`). Then run the gate, which must
exit 0: it catches a disagreement between the two manifest files after the
bump, a FILL-IN block or placeholder thumbnail, an unsafe thumbnail, a listed
shared reference that does not ship, and an apt package that no longer resolves
in the pinned mirror.

```bash
uv run --no-project --with 'pydantic>=2' python "$PT/validate_template.py" .
```

Fix all it reports, commit, and re-run until it is clean. `git status` must be
clean too. You do not mint a published commit: the lead's push mints one from
your final tree.

Then report **by hand**: Step 1 left your checkout at the published tip, whose
launcher is not the publishing workspace's.

```bash
mkdir -p data/.tasks/launch-task/<slug>/reports
# write the report (frontmatter + body, shapes in
# $LEAD_WORKTREE/.agents/shared/references/worker-reporting.md) to
# data/.tasks/launch-task/<slug>/reports/report.md, then:
cp data/.tasks/launch-task/<slug>/reports/report.md "$LEAD_WORKTREE/$FINISH_REPORT_PATH"
```

Valid `name:` values: `question`, `done`, `stuck`. A `done` body names your
worktree's absolute path (`git rev-parse --show-toplevel`) and the branch
`mngr/<slug>`. A `stuck` body includes the failing script's exit code and
quotes its stderr verbatim.
