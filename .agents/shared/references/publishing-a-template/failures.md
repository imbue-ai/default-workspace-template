# When a publish step fails

Every failure here is "fix the input and retry the step", or "stop and tell the
user what failed and that nothing was published". It is never "publish something
smaller": no hand-assembled subset, no `gh api` file upload, no `git init` of
just the app, no force-push. A template that does not boot is worse than no
template.

## Contents

- The assembly scripts
- The validator
- Checking GitHub access
- Creating the repo
- Pushing

## The assembly scripts

The worker runs `build_template.py` for a first publish and `build_update.py`
for an update, and reports `stuck` with the exit code and stderr. The codes
mean the same in both, except where the table says otherwise.

| Exit | Meaning | What to do |
|---|---|---|
| 1 | The secret scan found a credential in the included paths, or a scanner (betterleaks, kingfisher) is missing or errored. | A finding: tell the user which file (never the value) and stop, or drop/generalize the path and relaunch. A scanner problem: the environment is broken -- the stderr names the install command; never publish around it. |
| 2 | Usage error, or the script refused to run in the live workspace or a main checkout. For an update, also a delta that brings in a path the worker's checkout does not hold (stderr names each). | Fix the arguments; assembly only ever runs in the worker's throwaway worktree. A path the checkout lacks: write the delta again from the update's diff and relaunch. |
| 3 | The include set adds nothing beyond `BASE_REF`, or the update's delta leaves the published tree as it is. | Tell the user plainly; there are no empty template repos, and nothing to update. |
| 4 | The assembled tree's `system/supervisord.conf` does not parse, or realizes no programs at all. | First publish: the base is wrong; re-resolve `BASE_REF` and relaunch. Update: an approved change broke the config; tell the user which, and fix it or leave it out. (An included app with unmet requirements is expected and does not fail this.) |
| 5 | First publish: `BASE_REF` is not a bootable template tree (no `pyproject.toml`, `system/supervisord.conf` or `system/supervisord.conf.d`), or it descends from this workspace's `Initial workspace commit`. Update: the bundle does not hold the published tip the task names, the tip is not a bootable tree, or it has no template base under its snapshot commits. | First publish: re-resolve with `resolve_template_base.py` (for an `update-self:` merge the base is its second parent) and relaunch. Update: for a bundle that lacks the tip, fetch it again, re-bundle it and relaunch; for a tip that is not bootable or has no base, the published repo was not made by these tools: stop and tell the user. |
| 6 | First publish: the generated manifest did not validate, or the secrets check failed: an included program or MCP server runs under a `data/.secrets/<file>.env` no included `app.toml` or `SKILL.md` declares, or a declared variable is missing from this workspace's own file; or (stderr: `Cannot read the previous manifest`) this workspace's own `template.toml` does not parse. Update: the published `template.toml` cannot be read. | First publish: fix the declaration at its source (the `connect-external-service` skill documents the shapes), commit, and relaunch. For an unreadable `template.toml`, repair it in `/home/user/workspace` rather than deleting it (its lineage carries into the new manifest), commit, and relaunch. Update: tell the user the published manifest is broken; repairing it is a change to their repo, so ask first. |
| 7 | The empty version history could not be prepared or staged. | Read stderr for the failing tool or path. Fix the cause and relaunch the assembly worker. |
| 8 | A published skill follows a shared file under `.agents/shared/` that the template would not carry: it is neither in the base nor in the include set. stderr names each file and the skill. | Tell the user plainly, then add the file to the include set, or change the skill so it does not need it, and relaunch. Never publish around it: a workspace created from the template would hold a skill pointing at nothing. |

## The validator

`validate_template.py` lists every problem at once: fix them together, commit in
`$WT`, re-run. A declared apt package that does not resolve means it is not in the pinned
mirror -- ship it as an `env.d` unit instead, or drop it.

## Checking GitHub access

`github_access.py`:

- `UNKNOWN (...)`, exit 2: the gateway could not say whether the grant is there.
  File nothing while any kind is UNKNOWN. The reason in the parentheses says why:
  - `Desktop ... is unreachable` or `No desktop has announced itself to this
    machine`: the user's Imbue Studio app is closed or asleep, or has not
    connected to this machine yet. Whether a grant is missing cannot be told
    until the app answers, and approving one needs the app anyway: ask the user
    to open the app, then check again.
  - Anything else (`latchkey exited ...`, `unreadable answer: ...`, or another
    error from the gateway): the gateway did not answer properly. Check again;
    if it persists, stop and tell the user GitHub access could not be checked.

## Creating the repo

`github_repo.py create`:

- `request not permitted by the user`: the `github-rest-api` grant is missing or
  too narrow (repo creation needs `github-write-all`; `github-write-repos` does
  not cover `POST /user/repos`). Request it again.
- `name already exists`: ask the user for another name and re-run `create`.
- `was created, but GitHub did not confirm it is private` (or `public`): the
  repo exists, with nothing in it, and may not have the visibility the user
  chose. Stop, give the user its address (`https://github.com/` and the
  `<owner>/<repo>` the line starts with), and ask them to check it and delete
  it on GitHub. Never re-run `create` or push before they have.
- A `follow-up:` line about the lockdown: the repo exists and stays private unless
  the user chose public; carry on and mention it at the end.
- A `follow-up:` line saying README.md is missing or carries no
  `MINDS_TEMPLATE_REPO_URL`: the README, or its Open in Imbue Studio link's
  placeholder, is gone, so nothing was pointed at the new repo. Restore the
  README or fix the link in `$WT` and commit before the push.
- `was created, but committing README.md ... failed`: the repo exists (its
  `<owner>/<repo>` is still printed) and README.md already points at it. Commit
  README.md in `$WT` and go on to the push; never re-run `create`.

## Pushing

Never re-create the repo to retry a push. `push_snapshot.py` names the likely
cause:

- `... is a repo's main worktree` or `... does not exist`: `--worktree` was not
  `$WT` (an unset `$WT` names the cwd, usually the live workspace; a stale one
  names a removed worktree). Re-resolve `$WT` from the worker's `done` report and
  run the push again with it.
- `--parent ... is not a commit`: the value was empty or wrong (an unset
  `$BASE_REF`, a mistyped sha). Re-resolve it and run the push again.
- `docs/VERSION_HISTORY.md must hold the empty starter`: regenerate the starter
  from the assembly commit with
  `uv run --no-sync --project /home/user/workspace "$PTM/snapshot_ledger.py" "$WT" HEAD`.
  Stage only `docs/VERSION_HISTORY.md` with `git -C "$WT" add -f -- docs/VERSION_HISTORY.md`,
  commit it in the assembly worktree, and retry the push to the existing repo.
- the published `main` moved (non-fast-forward): someone else pushed there. Stop
  and tell the user; never force.
- `github-git-write` missing: request it again.
- HTTP 413: the push is larger than the gateway's body cap. A workspace that
  runs on a machine in the cloud (Imbue Cloud, or a VM in the user's own cloud
  account) has that machine's own cap, and updating the user's Imbue Studio app
  does not raise it; for one whose gateway is that app's (on the user's
  computer, or in a Modal sandbox), the app is older than the raised cap. Tell
  the user and stop.
- `workflow` scope: the stored GitHub credential cannot push `.github/workflows/`
  files. Tell the user and stop; never strip the files.
- A `follow-up:` line about the tag: the version is published; mention it.

If the push failed and you stop, leave the worker, `$WT` and its branch in place
so the user can retry, and record nothing in the ledger.
