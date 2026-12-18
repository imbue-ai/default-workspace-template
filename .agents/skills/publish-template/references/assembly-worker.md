# Assembling a template (the background worker's guide)

You are the worker `publish-template` dispatched. Your task file names the
template (`slug`, `title`, `description`), the `BASE_REF` to build on, the
include paths, any opted-in data paths, and the published-version
modifications the user confirmed. Do all of this in one run, with no
back-and-forth unless you are genuinely stuck.

## Steps

1. Assemble
2. Apply the published-version modifications
3. Write the manifest
4. Write the README
5. Design the thumbnail
6. Commit, check, report

Step 1 resets your checkout to the template base: every tracked file becomes
the base's version (this guide may not exist there), and everything gitignored
is deleted, your task file included. So first, from your worktree root:

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py data/.tasks/launch-task/<slug>/task.md)"
LEAD_WORKTREE="${LEAD_WORK_DIR:-$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")}"
PT="$LEAD_WORKTREE/.agents/skills/publish-template/scripts"
PTM="$LEAD_WORKTREE/.agents/skills/publish-template/python/publish_template_skill"
echo "PT=$PT PTM=$PTM LEAD_WORKTREE=$LEAD_WORKTREE FINISH_REPORT_PATH=$FINISH_REPORT_PATH"
```

`$PT` and `$PTM` are the publishing workspace's own copy of this skill's
`scripts/` and `python/publish_template_skill/`: use them for every tool, since
the base may carry older copies or none.
Note the four values: every command runs in a fresh shell, and after Step 1 the
task file is gone, so set the ones a command uses at its start. After Step 1,
re-read this guide at `$PT/../references/assembly-worker.md`; Step 3 and Step 4
name the files they need by their path in the publishing workspace.

## Step 1: Assemble

From your worktree root, in the publishing workspace's environment, with the
values from your task file:

```bash
uv run --no-sync --project "$LEAD_WORKTREE" "$PTM/build_template.py" \
    --base-ref <BASE_REF> --slug <slug> --title "<title>" --description "<description>" \
    --include <path> [--include <path> ...] [--data-include <path> ...]
```

It resets to the clean base, overlays the selected paths, runs the secret scan,
checks every shared reference a published skill follows ships, generates
`template.md`, `template.toml`, a placeholder `template.svg` and a `README.md`,
writes an empty version history, checks the base boots, and commits. On any
non-zero exit, report `stuck` with the exit code and stderr verbatim. Never
retry with different arguments and never assemble anything by hand.

## Step 2: Apply the published-version modifications

Skip this if the task says "None requested." These are edits the user wants in
the published copy only (a hardcoded channel replaced with a neutral default,
an account name removed); the live workspace keeps its own. Apply each one,
then re-scan every file you changed:

```bash
bash "$PT/scan_secrets.sh" <each modified file>
```

It is `scripts/scan_secrets.sh`, run with its config `scripts/betterleaks.toml`.
A finding means a modification did not fully remove a credential: fix it or
report `stuck`, never leave it in. A missing or failing scanner is a broken
environment: report `stuck`; there is no weaker fallback.

## Step 3: Write the manifest

Before you edit the manifest, read
`$LEAD_WORKTREE/.agents/shared/references/publishing-a-template.md`, "Editing
the manifest": the rules for both files, the front matter and the history logs.

`template.md` has `<!-- FILL-IN (publishing agent): ... -->` blocks. Replace
every one with real, specific content, or an explicit "none" sentence; never
leave a block or a blank section.

- **What it is / How it works.** For a reader who has never seen the original
  workspace: what it does, what it produces, which supervisord programs run
  it, which ports it uses and how the pieces connect.
- **Publication history.** Its first entry, `v1`, dated today.
- **Requirements**: what an adopter must deal with before this is theirs. Two
  kinds, both under this one heading:
  - **Activation**, one machine-readable line each, which the adopting agent
    acts on by itself before asking the user anything:
    - `requires_permission: <latchkey scope> / <permission>` for every service
      the code reaches through `latchkey curl` (e.g. `slack-api /
      slack-read-all`), with a matching `[[requirements.permission]]`;
    - `requires_llm: <which account type the code was built for, and whether
      it names an account or a model>` whenever included code calls an LLM,
      with a `[requirements.llm]` table. Code calls a model on one of the
      workspace's signed-in accounts (Anthropic, OpenAI, Google, a `pi` key),
      per `use-ai-integration`; `keyed` is an account billed per token,
      `keyless` a plan sign-in. An account id the code names exists only in
      this workspace, so list replacing it as an adaptation, as for a
      hardcoded key, endpoint or model;
    - `requires_secret:` lines are generated, with their
      `[[requirements.secret]]` entries, from the included apps' `app.toml`
      `[[secrets]]` and skills' `secrets:` front matter. Leave them as they
      are; a wrong one is fixed at its declaration (the
      `connect-external-service` skill documents the shapes), then Step 1 is
      re-run.

    A missing or vague activation line silently breaks adoption: the adopting
    agent never asks for what it does not see. The publisher confirms this
    list, so make it complete.
  - **Adaptation**, prose bullets: what an adopter must decide or rewire
    (stubbed integrations, hardcoded accounts or channels, data left out).
    Mirror each as `[[requirements.adaptation]]`.

  With nothing of either kind, write exactly: "No requirements -- runs as
  published, with no external permissions or secrets."
- **Environment.** What the included code needs INSTALLED beyond the stock
  workspace, derived from the code (every binary it shells out to, every
  global npm, uv or cargo tool it runs), not from what this machine happens to
  have. In `[environment]`: `apt` takes bare package names (the adopter's apt
  snapshot supplies versions); `npm_global`, `uv_tools` and `cargo_crates` are
  `name = "version"` maps. Anything with no package database (a downloaded
  binary, a browser) ships as a `system/scripts/env.d/<NNNN>-<slug>-<name>.sh`
  unit with `NNNN` >= 2000, added to the recipe's `include` and listed in
  `env_d_units`. Every apt package must resolve in the pinned mirror; the
  validator checks. With nothing needed, write exactly: "Nothing extra -- runs
  on the stock workspace environment."
- **The recipe** (`[recipe]`). `exclude`: every deliberate exclusion, both
  paths a reader might expect that were left out and features stripped from an
  included path; a later update re-runs the recipe, and this keeps them out.
  `modification_rules`: one per published-version modification, written as a
  RULE and never as the removed value ("replace the hardcoded team channel
  with a neutral default", never the channel's name): the point of the
  modification is that the value does not ship.

## Step 4: Write the README

`README.md` has FILL-IN blocks for "Why you care", "How to use it" and "Ideas
for making it yours". Before you fill them, read
`references/assembly-worker/readme.md` (after Step 1, at
`$PT/../references/assembly-worker/readme.md`). Leave the hero image and the
Open in Imbue Studio button exactly as generated, including the
`MINDS_TEMPLATE_REPO_URL` placeholder.

## Step 5: Design the thumbnail

`template.svg` is a generic placeholder and must never be published. Replace
the whole file with a bespoke SVG for THIS template: a clean, simple, iconic
picture of what it is or shows (a stylized miniature of its main screen, or
its core object), derived from the code and the manifest, under the
thumbnail rules in "Editing the manifest".

## Step 6: Commit, check, report

Commit the modifications, manifest, README and thumbnail on your branch
(`mngr/<slug>`). Then run the gate, which must exit 0:

```bash
uv run --no-project --with 'pydantic>=2' python "$PT/validate_template.py" .
```

It is `scripts/validate_template.py`, and checks everything at once (the TOML schema, markdown and TOML agreement, no
FILL-IN block left, a real and inert thumbnail, every `env.d` unit and listed
shared reference shipping, every apt package resolving), so fix all it
reports, commit, and re-run until it is clean. `git status` must be clean too.

Then report **by hand**: Step 1 replaced `.agents/skills/launch-task/` with
the base's copy, whose launcher is not the publishing workspace's.

```bash
mkdir -p data/.tasks/launch-task/<slug>/reports
# write the report (frontmatter + body, shapes in
# $LEAD_WORKTREE/.agents/shared/references/worker-reporting.md) to
# data/.tasks/launch-task/<slug>/reports/report.md, then:
cp data/.tasks/launch-task/<slug>/reports/report.md "$LEAD_WORKTREE/$FINISH_REPORT_PATH"
```

Valid `name:` values: `question` (a gate, at any point), `done`, `stuck`. A
`done` body names your worktree's absolute path (`git rev-parse
--show-toplevel`) and the branch `mngr/<slug>`; the lead publishes from there.
A `stuck` body includes the failing script's exit code and quotes its stderr
verbatim.
