---
name: publish-template
description: Publishes a whole workspace as a template, a bootable snapshot of what was built here on a new GitHub repository of the user's, which other workspaces can be created from or adopt. Use when the user asks to publish, share or export their workspace, their whole setup or several things that work together as a reusable template. Not for one app (publish-app) or a new version of a template already published (update-published-template).
metadata:
  author: imbue
---

# Publish a template

A template is a clean, **bootable** snapshot of what this workspace built,
published to a GitHub repo so another workspace can be created FROM it, or
merge it in. Each repo holds exactly one template: `template.md` (prose),
`template.toml` (recipe, requirements, environment, base, lineage) and
`template.svg` (thumbnail), at the root of the full workspace tree. A
background worker assembles the snapshot in its own worktree; you run the
conversation, the GitHub side and the push.

Most sharing is of one app, which is not done this way: the `publish-app`
skill publishes a single app, which `install-app` adds to any workspace. A
template hands over the workspace itself: several apps that work together,
skills and routines that belong to no app, services, chat behavior, config.
When it is unclear which the user means ("can you share my tracker?" in a
workspace that holds other things too), ask: just that app, or the whole
setup.

## Standing rules

1. **After assembly, nothing touches the live workspace.** From the worker's
   `done` report on, every command runs with cwd = `$WT` (the worker's
   worktree), and `$WT`'s tree is what gets published. Never merge the
   worker's branch (ignore `lead-proxy.md`'s default `done` handling here),
   check it out, reset to it, or run a tree operation from
   `/home/user/workspace`: the assembled tree looks nothing like the
   workspace's HEAD, and merging it deletes the workspace's own files. The one
   write is Step 10's ledger entry, made by a script after a successful push.
2. **Bootable or nothing.** What ships is always the full tree the assembly
   builds. When a step fails, read
   `.agents/shared/references/publishing-a-template/failures.md`: fix the real
   cause and retry the step, or stop and tell the user nothing was published.
   Never improvise a smaller publish (an app directory alone, files uploaded
   through the API, an orphan commit).
3. **Two gates only the user can pass**: the scope gate (Step 2) before any
   assembly, and the publish gate (Step 6) before the repo exists. Each needs
   an explicit reply to THAT message. The original "publish this", an earlier
   gate and approving a GitHub permission do not count, and your own checks
   are verification, not confirmation.

Values carried through the flow; note each when you resolve it, since every
command runs in a fresh shell:

- `slug`: the title lowercased, each run of characters outside
  `[A-Za-z0-9._-]` collapsed to `-`, leading and trailing `-` stripped.
  `repo_name` defaults to it; a name the user picks must match
  `^[A-Za-z0-9._-]+$` and not start with `-`.
- `BASE_REF` and `SOURCE_SHA` (Step 3), `$WT` (Step 5), `REPO` (Step 8),
  `PUBLISHED` (Step 9).
- `PT` and `PTM`, the publish tools: this skill's `scripts/` and
  `python/publish_template_skill/`, always the live workspace's copy, as
  `.agents/shared/references/publishing-a-template.md` defines them. Before
  the first tool, read that file: Steps 5 and 7 to 11 follow its sections.

In the user's progress view these are a handful of plain steps ("Decide what
to share", "Build the shareable copy (in the background)", "Publish it to
GitHub"), not this list.

## Steps

1. Somewhere to publish to
2. Scope questions, then the scope gate -- ends the turn
3. Resolve the base and the source commit
4. Dispatch the assembly worker
5. Check the worker's result
6. The publish gate -- ends the turn
7. GitHub access
8. Create the repo
9. Push and tag
10. Record it, and check the published page
11. Close out

## Step 1: Somewhere to publish to

Ask this first: an interview and an assembly are wasted with nowhere to put the
result.

> To publish, we'll post the code for your template on your own account on a
> code-hosting platform such as GitHub. Do you have a GitHub account?

- **Yes:** check GitHub access now (Step 7, with `--need api --need git-write`)
  and file what is missing, so the approval waits in Imbue Studio while
  assembly runs.
- **No:** point them at <https://github.com/signup> (a free account is enough)
  and wait until they have one.
- **Another platform:** publishing is built for GitHub (the latchkey scopes,
  repo creation, the README's links). Say so and offer GitHub; research their
  platform only if they cannot use GitHub, before promising anything.

## Step 2: Scope questions, then the scope gate

Before you propose what to include, read `references/scope.md`: it says how to
turn what the user names into include paths, how apps with records and data
travel, and what cannot go in as it is. When this workspace already has a
`template.toml`, also read `references/earlier-template.md`.

Ask in plain language, never listing files at the user: what to include, what
data, what to change in the published copy only, and a name. Then send ONE
message saying:

- what WILL be included (features and the non-personal data that ships with
  them, not file lists);
- what will NOT be that they might expect (their personal data, the
  workspace's other apps, secrets);
- anything near the personal/non-personal line, for them to settle;
- the published-copy changes you will make, or "none";
- the proposed title and repo name, marked as adjustable;
- that the repo will be private by default.

End your turn and wait for their reply.

A rename after this point never relaunches the worker: its name and branch
never reach the published repo. Before assembly, pass the new values to the
task file. After it, edit `title:` in `template.md`'s front matter and
`[template].title` (and `slug`, for a new slug) in `template.toml`, and commit
in `$WT`.

## Step 3: Resolve the base and the source commit

In `/home/user/workspace`, with no network (never fetch or pull upstream for
this):

```bash
BASE_REF=$(python3 .agents/shared/scripts/agents_shared/resolve_template_base.py)
SOURCE_SHA=$(git rev-parse HEAD)
for required in pyproject.toml system/supervisord.conf system/supervisord.conf.d; do
    git ls-tree --name-only "$BASE_REF^{tree}" -- "$required" | grep -q . || echo "MISSING: $required"
done
```

`BASE_REF` is the template state this workspace is on: the second parent of
the newest `update-self:` merge, or else the `Initial workspace commit`. Never
the merge itself, and do not look for an older "cleaner" commit. Only if the
script exits 1 (no marker at all) use the first-parent root,
`git rev-list --first-parent HEAD | tail -1`, never a bare `--max-parents=0`
lookup, which can land on a subtree's root. Anything `MISSING`: walk forward
along the first-parent chain to the first commit that passes, or ask, rather
than launching. `SOURCE_SHA` is what Step 10 records as the commit this
version was cut from; capture it now.

## Step 4: Dispatch the assembly worker

Only after the user replied to the scope gate. Per `launch-task`, the
delegation is one step in your timeline. If an earlier attempt left a worker or
branch named `<slug>`, remove it first (`create_worker.py destroy --name
<slug>`, then `git branch -D mngr/<slug>`).

Write the task file (parameters only; the worker's instructions are its own
guide):

````bash
mkdir -p data/.tasks/launch-task/<slug>
cat > data/.tasks/launch-task/<slug>/task.md << 'TASK_EOF'
---
finish_report_path: data/.tasks/launch-task/<slug>/reports/report.md
---

# Task: Assemble the "<title>" template

Before anything else, read `.agents/skills/publish-template/references/assembly-worker.md`
in your checkout and follow it. Its first step replaces your checkout with the
template base, so read it now.

- slug: <slug>
- title: <title>
- description: <description>
- BASE_REF: <BASE_REF>
- include paths, and what each is:
  - <path> -- <what it is and its role>
- data paths (opted in): <path> ..., or none
- published-version modifications: <one line each: file and the change>, or "None requested."
- context: <what it does for its user, known gaps, the accounts and services it
  depends on -- what the worker needs to write a good manifest and thumbnail>
TASK_EOF
````

Launch it, then await its report in the background:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
    --name <slug> --template worker \
    --runtime-dir data/.tasks/launch-task/<slug>/ \
    --task-file data/.tasks/launch-task/<slug>/task.md
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name <slug> --task-file data/.tasks/launch-task/<slug>/task.md
```

Handle `question` gates and timeouts per `.agents/shared/references/lead-proxy.md`.
On `stuck`, look the exit code up in the failures file, tell the user plainly,
and fix the input and relaunch, or stop.

## Step 5: Check the worker's result

On `done`, check the worker's tree as the shared file's "Checking the worker's
tree" says, with `<parent>` = `$BASE_REF`; every path must fall within an
include or data path the user confirmed.

## Step 6: The publish gate

Present the publish ONCE, in plain language, with cwd = `$WT`:

- the **title**, **description** and **repo name**;
- the **visibility**: private by default. If they choose public, say in the
  same breath that it ships under the MIT license;
- **what it contains**, from Step 5's diff: the apps and features, in plain
  terms, so they can confirm nothing else is in it;
- **what adopting it installs**, from `template.toml`'s `[environment]` ("it
  also installs poppler-utils"), or that it needs nothing extra;
- the **published-copy changes** that were made, so they see their removals
  happened;
- the **permissions and secrets an adopter must grant**, from the manifest's
  Requirements: "whoever adopts it will need to connect <X> and <Y> -- does
  that look right and complete?" A gap here silently breaks adoption;
- the **thumbnail**, embedded: `![<title> thumbnail](<WT>/template.svg)` with
  the real absolute path;
- the **README**, shown as a page: read `references/readme-review.md` and
  follow its "Show the user the README".

End your turn and wait for their explicit go-ahead to THIS message. Apply any
edits they ask for in `$WT` under the shared file's "Editing the manifest",
show a rewritten README again until they are happy, and commit there before
going on. If they abort, stop and leave everything in place.

## Step 7: GitHub access

Follow the shared file's "GitHub access" with `--need api --need git-write`
(creating the repo, then pushing to it), rationale "Publish this template as a
new GitHub repo on your account."

## Step 8: Create the repo

```bash
uv run --no-sync --project /home/user/workspace "$PTM/github_repo.py" create --name <repo_name> --description "<description>" \
    --visibility private --worktree "$WT"
```

(`--visibility public` only if the user chose it.) It creates the repo, closes
its issues, wiki, projects, discussions and outside pull requests, and points
the README's Open in Imbue Studio button at it with a commit in `$WT`. It
prints `<owner>/<repo>`; keep it as `REPO`. On a public repo, also tell the
user the two things GitHub will not let you close: pull requests can only be
limited to collaborators, and a personal public repo can always be forked.

## Step 9: Push and tag

Push as the shared file's "Pushing" says, with `--parent "$BASE_REF"` and no
tag, then add the topic that makes templates findable as a group:

```bash
uv run --no-sync --project /home/user/workspace "$PTM/push_snapshot.py" \
    --worktree "$WT" --parent "$BASE_REF" --repo "$REPO" \
    --message "template: <slug>

Assembled on clean DEFAULT_WORKSPACE_TEMPLATE base $BASE_REF (provenance link only; no upstream fetch)." \
  && uv run --no-sync --project /home/user/workspace "$PTM/github_repo.py" topic --repo "$REPO"
```

Keep the commit it prints as `PUBLISHED`. If only the topic call fails, the
publish stands; mention it as a follow-up.

## Step 10: Record it, and check the published page

Record the version as the shared file's "Recording the version" says, with
`--repo-url "github.com/$REPO" --note "first published"`.

Then read `references/readme-review.md` and follow its "Verify the published
page". To fix something, edit it in `$WT`, commit, and re-run Step 9's
`push_snapshot.py` command alone with `--parent "$PUBLISHED"`, so the fix
fast-forwards onto your own publish (with `--parent "$BASE_REF"` it is refused
as if someone else had pushed). Keep the new commit as `PUBLISHED` and check
again. Record nothing more.

## Step 11: Close out

Close out as the shared file's "Closing out" says, and give the user the
repo's URL in your final message.
