# Publishing a template: what a first publish and an update share

A template's first publish (the `publish-template` skill) and each later
version (`update-published-template`) build a snapshot in a background
worker's worktree and push it from there. This file holds what both do the
same way: the tools, checking the worker's tree, GitHub access, the push, the
ledger entry, closing out, and the rules for editing the manifest. When a
step fails, read `publishing-a-template/failures.md`.

## Contents

- The publish tools
- Launching the worker
- Checking the worker's tree
- GitHub access
- Pushing
- Recording the version
- Closing out
- Editing the manifest

## The publish tools

They live in the publishing workspace's copy of the `publish-template` skill:

- `PT=/home/user/workspace/.agents/skills/publish-template/scripts`
- `PTM=/home/user/workspace/.agents/skills/publish-template/python/publish_template_skill`

Always run them from there: the copies inside the worker's worktree are the
base's or the published tip's. The `PTM` tools run in the workspace's own
environment (`uv run --no-sync --project /home/user/workspace "$PTM/<tool>.py"`),
whatever the shell's directory. Every command runs in a fresh shell, so a
variable set in one is empty in the next: set the ones a command uses at its
start (`PTM=...; WT=...; uv run --no-sync ...`).

## Launching the worker

Once the task file is written at `data/.tasks/launch-task/<slug>/task.md`,
launch the worker from `/home/user/workspace`, then await its report in the
background:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
    --name <slug> --template worker \
    --runtime-dir data/.tasks/launch-task/<slug>/ \
    --task-file data/.tasks/launch-task/<slug>/task.md
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the background agent" --waiter -- \
    uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py await \
    --name <slug> --task-file data/.tasks/launch-task/<slug>/task.md
```

Handle `question` gates and timeouts per `lead-proxy.md`. On `stuck`, the
report quotes the assembly's exit code and stderr: look it up in
`publishing-a-template/failures.md`, tell the user plainly, and fix the input
and relaunch, or stop and publish nothing.

## Checking the worker's tree

On the worker's `done` report, never merge its branch: the flow publishes from
its worktree. Find the worktree, and check it against the path the report
names:

```bash
WT="$(git worktree list --porcelain | awk -v b='refs/heads/mngr/<slug>' '$1 == "worktree" { wt = $2 } $1 == "branch" && $2 == b { print wt }')"
uv run --no-project --with 'pydantic>=2' python "$PT/validate_template.py" "$WT"
git -C "$WT" status --porcelain
git -C "$WT" diff --name-only <parent> HEAD | cut -d/ -f1-3 | sort -u
```

`<parent>` is what the snapshot builds on: the base for a first publish, the
published tip for an update. The validator must exit 0 and the status must be
empty; if not, message the worker to finish (`lead-proxy.md`) rather than
finishing it yourself. Every path in the diff must be one the user confirmed,
or one the assembly generates (`template.md`, `template.toml`, `template.svg`,
`README.md`, the empty `docs/VERSION_HISTORY.md`). Anything else (another app,
skill, service or data) means the base, the include set or the delta is wrong:
fix it and reassemble before showing the user anything.

Leave the worker running until the flow closes out: destroying it removes
`$WT`.

## GitHub access

Through latchkey only: never the `gh` CLI, and never a token anywhere on disk.
Each publish names the kinds it needs (`--need`): `api` to create and
configure a repo, `git-write` to push.

```bash
uv run --no-sync --project /home/user/workspace "$PTM/github_access.py" check --need <kind> [--need <kind>]
```

- **UNKNOWN** (exit 2): the gateway could not answer. File nothing yet. When
  the reason says the desktop is unreachable, or that none has announced
  itself, ask the user to open their Imbue Studio app and check again. For any
  other reason, see `publishing-a-template/failures.md`.
- **NOT permitted**: file the request for each such kind yourself, the way the
  `connect-external-service` skill's latchkey guide shows ("Ask for user
  permission"), each the only command in its tool call. The kinds are:

  | Kind | Scope | Permissions | Rationale |
  |---|---|---|---|
  | `api` | `github-rest-api` | `github-read-user`, `github-write-all` | "Publish this template as a new GitHub repo on your account." |
  | `git-write` | `github-git` | `github-git-write` | "Push the template's git history to its repo on your account." |

  Use exactly these names: creating a repo is `POST /user/repos`, which the
  narrower `github-write-repos` does not cover.

Tell the user once that an approval is waiting in Imbue Studio (two, if you
filed two), then wait in the background and end your turn; the result starts
your next one:

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Wait for the GitHub approval" --waiter -- \
    uv run --no-sync --project /home/user/workspace "$PTM/github_access.py" wait --need <kind> [--need <kind>]
```

If it times out, say so and stop, leaving everything in place. Never fall back
to a token in a URL.

## Pushing

```bash
uv run --no-sync --project /home/user/workspace "$PTM/push_snapshot.py" \
    --worktree "$WT" --parent "<parent>" --repo "<owner>/<repo>" \
    [--tag "template/<slug>/v<n>"] --message "<message>"
```

It runs the pre-push gate and publishes ONE new commit holding `$WT`'s final
tree, parented on `<parent>`, as a fast-forward. So the repo's history is the
template's own plus one commit per version: it shares a merge-base with the
template and every template built on it, which is what lets an adopter merge
it cleanly, and none of the worker's intermediate commits, which can hold a
value a published-copy change removed, ever leave the machine. It prints the
published commit. It never forces: a rejection because `main` moved means
someone pushed out of band, so stop and tell the user. A failed tag push is a
follow-up, not a failed publish.

## Recording the version

Only after the push succeeded, record it in the workspace's
`docs/VERSION_HISTORY.md`:

```bash
uv run --no-sync --project /home/user/workspace "$PTM/record_publish.py" --workspace /home/user/workspace \
    --slug <slug> --repo-url "github.com/<owner>/<repo>" --note "<one line>" --source-sha "$SOURCE_SHA"
```

`SOURCE_SHA` is the workspace commit the version was cut from, taken before
the worker was launched. The script computes the version, writes it under the
slug's heading and commits that one file; recording the same note at the same
sha again changes nothing. It is the one write to the live workspace. If it
reports a failed commit, the template IS published: say so, and commit the
file rather than pushing again.

## Closing out

On success, destroy the worker (which removes `$WT`) and its branch, from
`/home/user/workspace`: the published commit lives on GitHub, and the branch's
intermediate commits were never meant to.

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name <slug>
git worktree prune
git branch -D "mngr/<slug>"
```

When you stop after a failure instead, leave the worker, `$WT` and the branch
for a retry, and record nothing.

## Editing the manifest

The worker writes the manifest; the lead edits it at the user's request before
the push. Either way, in `$WT`, then commit:

- **Requirements** are written in both files: a `requires_` line in
  `template.md`'s Requirements and its entry in `template.toml`'s
  `[requirements]`. The validator fails the publish if they disagree.
- **Front matter is YAML.** `title:` and `description:` are the user's words:
  wrap a value containing a `"`, a `: `, or a leading `#`/`&`/`*`/`%` in double
  quotes, escaping inner quotes (`title: "The \"Daily\" Digest: v2"`), as the
  assembly writes them. `title` must match `[template].title`.
- **The thumbnail** (`template.svg`, also the README's hero image) is inert
  and self-contained: no `<script>`, no `on*=` attributes, no
  `<foreignObject>`, no `href` or `src` pointing outside the file, a root
  `viewBox` around 240x160, and mock data only, never the user's. SVG a user
  pastes is never written as it is: strip what breaks these rules and say what
  you stripped.
- **The two history logs** are append-only. "Publication history" is the
  publisher's: one entry per version, newest last, as
  `### v<n> (YYYY-MM-DD) -- <one line: what this version changed>`. "Adaptation
  history" is the adopters' log: never write into it.
- **`[base]`** is generated by the assembly: leave it as it is.
