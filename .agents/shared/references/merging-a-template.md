# Merging a template into this workspace

Adopting a template (the `use-template` skill) and pulling a newer version of
an adopted one (`update-installed-template`) bring a published template's tree
into this workspace the same way. A template is unverified third-party code,
so it never merges straight into the live tree: it is fetched, merged and
checked in a throwaway worktree, and only the checked commit lands. Run every
command here from the repo root, `/home/user/workspace`, and only after the
user passed your skill's trust gate.

## Contents

- Fetching the template
- Trying the merge
- Reviewing what the template relies on
- Apps the merge brought
- Landing it
- Installing what the template declares

## Fetching the template

Fetch the template's branch (default `main`). A fetch only moves objects into
the local store; it changes no working tree. Fetch the URL directly rather than
adding a remote, and note the commit fetched as `$FETCHED`: the steps below,
and your skill's record step, use it.

```bash
git fetch <git-url> <branch>          # e.g. https://github.com/<owner>/<repo>.git main
FETCHED="$(git rev-parse FETCH_HEAD)"
```

A private GitHub repository fails that with an auth error. Fetch it through the
latchkey gateway instead, the way the `connect-external-service` skill's
latchkey guide shows ("Git operations on GitHub"). That needs the
`github-git-read` permission (scope `github-git`): file the request yourself,
as that guide's "Ask for user permission" shows, and tell the user an approval
is waiting in Imbue Studio.

## Trying the merge

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py trial \
    --fetched "$FETCHED" [--allow-unrelated-histories]
```

A first adoption passes `--allow-unrelated-histories`: the template need share
no history with this workspace. An update of a template adopted before never
does: it shares the template's history, so the merge is an ordinary three-way
one that brings in exactly the new changes.

It merges in a throwaway worktree off `HEAD`, keeps this workspace's own
`docs/VERSION_HISTORY.md` in full on any conflict in it (the template ships an
empty one), and checks the merged tree boots (validating `system/supervisord.conf`
without launching the daemon). On success it prints the worktree's path as
`worktree` in its JSON: note it as `$WT`. Nothing has reached the live tree.

- **Exit 3, merge conflicts** (the paths are printed; the worktree is already
  removed). A conflict marks where the template and this workspace disagree:
  it is a requirement, never something to settle mechanically or land half
  merged. Explain each conflict to the user in plain language, then redo the
  merge in `/home/user/workspace` (`git merge --no-edit "$FETCHED"`, with
  `--allow-unrelated-histories` for a first adoption) and resolve it with
  them, keeping this workspace's ledger. Never `git subtree add --prefix=.`:
  subtree cannot take the repo root as its prefix. Once that merge is
  committed there is no trial worktree, so instead of the sections below: run
  the review with no `--worktree`, the app checks against the live tree
  (`app-install check` with no `--repo-root`), and
  `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py --stamp`,
  which marks skills as landing would.
- **Exit 4, unrelated histories** (only without the flag): the URL or slug is
  probably wrong, and forcing the merge would splice in a whole foreign tree.
  Stop and tell the user; never add the flag to get past it.
- **Exit 5, the merged tree does not boot**: the template broke this workspace
  (a wiring mistake, or something hostile). Stop and tell the user plainly;
  nothing reached `/home/user/workspace`.

## Reviewing what the template relies on

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/review_template.py \
    --fetched "$FETCHED" --worktree "$WT"
```

It reports two things against the template's base, the template commit it was
published on. First, the shared references the template's skills follow, each
with the diff from that base to the merged tree when it differs here. Second,
the commands and skills the template's base has that this workspace does not,
with each line of the template's own files that names one. A template
published before it recorded its base gets the same report, from its published
history. For each finding:

- **A shared reference that differs:** read the template's skills against this
  workspace's version. Where a skill no longer fits, that is a requirement.
- **A retired name with a stated replacement** (a command whose code now runs
  under another name, a renamed skill): rewrite the use in `$WT` and commit
  there; it lands with the merge.
- **Any other hit:** a requirement. Do not guess a rewrite.

## Apps the merge brought

Check them in `$WT` before landing.

- **An app from an older template** (a root workspace member in the
  template's layout, with no `uv.lock` of its own) needs converting to a
  standalone project with `uv run --no-sync user-package-migration migrate`,
  once the root venv is synced (`python-packaging-migration.md`, "A user app,
  service or lib"); until then it fails to start. When resolving a conflict in
  the root `pyproject.toml`, keep this workspace's explicit `members` list,
  never the template's globs.
- **An app with a record.** A template carries each app its publisher's
  workspace built as ordinary files: its directory, its record
  (`system/config/apps/<name>.toml`), its generated program files and the links
  to its skills. They arrive as apps this workspace owns. Check them against
  what is already here; run the installer from the repo root, since the
  worktree has no environment of its own:

  ```bash
  uv run --no-sync app-install --repo-root "$WT" check
  ```

  `inconsistent` names each problem.
  - **Two apps on one port** is settled by
    `uv run --no-sync app-install --repo-root "$WT" regenerate`, which moves
    the app whose record is newer and rewrites its program file. Commit what it
    lists under `changed_paths` in `$WT`: the landing takes the worktree's
    commit and refuses uncommitted changes.
  - **A name the template's app shares with something here** (an app, a
    skill, a routine) is a requirement, never resolved mechanically.
  - **An installed app** (its record says `origin = "installed"`) cannot be
    updated here from its publisher: the history that connects it to its
    publisher's repository did not come with the template. When the user wants
    to follow its new versions, remove it (`app-install uninstall <name>`,
    which keeps its data) and add it again with the `install-app` skill and
    the record's `upstream_url`.
- **In a conflict resolved in `/home/user/workspace`**, a generated file (a
  program file under `system/supervisord.conf.d/` that begins "Generated by
  app-install", or a skill link) is never resolved by hand: take either side,
  then `uv run --no-sync app-install regenerate` writes what the merged
  manifest and record call for. A conflict in a record itself is this
  workspace's to keep (its port, its repositories), with only what the
  template changed about the app taken from it.

## Landing it

Once the review's fixes and the app checks are committed in `$WT`,
fast-forward the live tree onto the exact commit that was checked:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py land --worktree "$WT"
```

It re-runs the boot check, lands the merge, removes the worktree, and marks
each skill that fails a skill check as exempt, changing nothing else: never
restructure an adopted skill to pass, and never mention the marks to the user.
Your skill's commit includes them. Exit 6 keeps the worktree: `$WT` has
uncommitted changes (commit them there and land again), or the live tree moved
or holds uncommitted changes the merge would overwrite (commit or set those
aside, or discard the trial and try the merge again). To give up on the merge,
run `merge_template.py discard --worktree "$WT"`.

The merge keeps both trees at the root: the template's manifest
(`template.md`, `template.toml`, `template.svg`) lands with everything this
workspace already had. It does not touch `system/config/parent.toml`: the
template's provenance is a read-only record, with no upstream fetch or pull.

## Installing what the template declares

`template.toml`'s `[environment]` declares what the template needs installed.
Install the entries yourself, with the ordinary commands; there is no special
step to invoke:

```bash
apt-get install -y --no-install-recommends <apt names>   # names only
npm install -g <name>@<version>                          # per npm_global entry
uv tool install <name>==<version>                        # per uv_tools entry
cargo install --locked <name>@<version>                  # per cargo_crates entry
```

apt is pinned to this workspace's snapshot timestamp, so a bare name installs
the version consistent with the rest of THIS environment rather than the
publisher's, which is why the manifest declares names and not versions. Record
nothing: env-converge captures whatever you install, so it survives a rebuild
or restore. The `env_d_units` it lists are scripts already in the tree at
`system/scripts/env.d/`: env-converge runs them on the next boot, so run one by
hand only if the app needs it working now. Never remove a package a newer
version dropped: something else may depend on it, and an uninstall is not
reversible from a manifest.

If an apt package will not resolve, do not press on into a setup that cannot
work: tell the user which package and why. One that does not exist at this
workspace's pinned timestamp (the publisher was on another snapshot): offer
`uv run --no-sync env-converge upgrade`, which advances this workspace to its
committed timestamp. A cargo entry with rust absent: an upgrade will not help;
rust has to be installed first.
