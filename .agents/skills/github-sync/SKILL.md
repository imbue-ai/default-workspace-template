---
name: github-sync
description: Gives one app a private repository of its own holding the app and its history, or enables, checks, or disables GitHub sync for the whole workspace, which auto-pushes every commit to a dedicated private repo and keeps each app's repository current; one never turns on the other. Use when the user asks to push or put an app on GitHub, to give someone access to an app without publishing it, to back up or sync the workspace to GitHub, enable auto-push, or asks about GitHub sync status. Not for publishing an app as a version others can install (publish-app), nor for workspace data, which is not synced (the host backup covers it).
compatibility: Requires latchkey and the user approving GitHub permissions in the Imbue Studio app.
metadata:
  author: imbue
---

# GitHub sync

GitHub sync is opt-in. Nothing syncs until this skill enables it. Once
enabled, three pieces work together (see `system/libs/github_sync/README.md`):

1. `origin` points at a dedicated **private** GitHub repo for this workspace.
2. Global git wiring routes all `https://github.com/...` traffic through the
   latchkey gateway (credential injected server-side; no token in the
   container) and activates the `post-commit` hook, so every commit on any
   checkout -- main repo and worker worktrees -- auto-pushes its branch.
3. The `[program:github-sync]` service is a watchdog: every 60s it re-applies
   the git wiring (self-healing gateway port changes) and re-verifies the repo
   stays private, halting the hook's pushes if it ever isn't. The same pass
   keeps each app's dev repository current.

What is synced is exactly what is committed to git. Workspace data under
`data/` (memories, tickets, uploads, per-app data) is gitignored and is
NOT shipped to GitHub -- the restic `host-backup` service covers it.

## One app, or the whole workspace

Two requests, and one never turns on the other:

- **The whole workspace** ("back up my Studio", "sync everything"): "Enable"
  below.
- **One app** ("push this app to GitHub"): give that app its own private
  repository and leave workspace sync off. Follow "One app, without syncing
  the workspace" in `references/app-dev-repositories.md`, never "Enable".

When the request does not say which, ask first.

## Contents

- One app, or the whole workspace
- Hard rules
- Enable
- App dev repositories
- Status
- Repair (workspace recreated from a synced repo)
- Disable

## Hard rules

- **Private repos only.** Never create a public repo, never point sync at a
  public repo, and never work around a visibility halt. If the user asks for
  a public sync repo, decline and explain: agents can push secrets or other
  sensitive data without realizing it.
- **Everything flows through latchkey.** Never ask the user for a GitHub
  token and never embed credentials in URLs or git config.
- `origin` is reserved for the sync repo. Upstream-template operations keep
  using `system/config/parent.toml` (see the update-self skill) and are unaffected.
- **A dev repository is private, never a way to publish.** Publishing an
  app is the `publish-app` skill, which scans and filters what it shares.

## Enable

1. **Check current state**: `uv run --no-sync github-sync status`. If `is_configured`
   is already true, jump to "Status" (or "Repair" if the service is
   unhealthy). Also run `supervisorctl status github-sync` (it errors when no
   such program exists -- expected before enable).

2. **Request GitHub permissions** through latchkey: two requests, each the
   **only** command in its tool call, sent back to back without waiting for
   the first verdict. Do both **before any other GitHub call**, and say up
   front that two approvals are coming; never ask for more later in the flow.
   Before you send them, read `references/permissions.md`: it holds the two
   exact requests, why none of their permissions may be trimmed, and how to
   tell a missing grant from a refused endpoint. Then wait for both approval
   messages.

3. **Pick the repo.** Default: create a brand-new private repo named after
   the workspace (`$MINDS_WORKSPACE_NAME`), owned by the authenticated GitHub
   account (read its `login` from `latchkey curl -s https://api.github.com/user`).
   Confirm the name and owner with the user first; they can name an org
   instead. One exception: if `git remote get-url origin` already points at a
   user-owned repo (not `imbue-ai/default-workspace-template` or another
   shared template), ask whether to reuse it or create a fresh one --
   recommend a fresh dedicated repo unless they have a specific reason.
   Reused repos must be verified private and writable like new ones.

4. **Create the repo** (skip if reusing):

   ```bash
   latchkey curl -s -X POST https://api.github.com/user/repos \
     -H 'Content-Type: application/json' \
     -d '{"name": "<repo-name>", "private": true, "description": "Private sync repo for the <workspace> Imbue Studio workspace"}'
   ```

   (For an org: `POST https://api.github.com/orgs/<org>/repos`.) On a 422
   name-taken error, append `-2`, `-3`, ... and retry. The response JSON must
   contain `"private": true` -- if it does not, delete/abandon the repo and
   stop; do not proceed with a public repo. The response's `full_name` is the
   authoritative `<owner>/<repo>` to use from here on.

5. **Point origin at it and record the config**:

   ```bash
   git remote set-url origin https://github.com/<owner>/<repo>.git \
     || git remote add origin https://github.com/<owner>/<repo>.git
   ```

   Write `data/system/github_sync.toml` (this file is the "sync is
   enabled" marker for the service and the post-commit hook; it lives under
   the gitignored `data/system/` with the other runtime-written config):

   ```toml
   # Written by the github-sync skill. Presence of this file enables GitHub
   # sync; `uv run --no-sync github-sync status` reports on it.
   repo_url = "https://github.com/<owner>/<repo>"
   ```

6. **Wire git through the gateway**: `uv run --no-sync github-sync wire-git`. From now
   on plain `git push`/`git fetch` against github.com works in every
   checkout, and the post-commit auto-push hook is active.

7. **Verify private before any push**: `uv run --no-sync github-sync check-visibility`
   must print `private` (exit 0). If not, stop and surface the problem.

8. **Initial sync**: push the current branch and any existing worker
   branches:

   ```bash
   git push --set-upstream origin "$(git branch --show-current)"
   for b in $(git for-each-ref --format='%(refname:short)' refs/heads/ | grep -v -x -e "$(git branch --show-current)"); do git push origin "$b"; done
   ```

9. **Add the service.** Its program file ships with the library, not among the
   installed programs, so that nothing runs until sync is enabled. Copy it in
   as a file of its own, so enabling sync never collides with an app being
   scaffolded at the same time, and load it:

   ```bash
   cp system/libs/github_sync/github-sync.conf system/supervisord.conf.d/
   date -u +%Y-%m-%dT%H:%M:%SZ
   supervisorctl reread && supervisorctl update
   supervisorctl status github-sync
   ```

   Supervisord's `RUNNING` alone does not prove the service started: the
   program counts as running while its `uv sync` is still at work, and it
   restarts forever. The proof is the service's own status:
   `uv run --no-sync github-sync status` shows a `service` entry, with a
   `timestamp` (UTC) later than the `date -u` above, once `github-sync run` has
   written its first status; it writes one every tick. If `service` stays
   empty or old while `supervisorctl status github-sync` cycles through
   `BACKOFF` or `EXITED`, read `/var/log/supervisor/github-sync-stderr.log`
   and fix that before you commit.

10. **Commit the enablement**: the `github-sync.conf` now in
    `system/supervisord.conf.d/` (the config file is gitignored under
    `data/system/`). The now-active hook pushes the commit.

11. **Give each app its dev repository**: follow "When sync is enabled" in
    `references/app-dev-repositories.md`.

12. **Report**, in plain language (`.agents/shared/references/user-facing-language.md`):
    where the copy lives (the repo URL, since they may want to open it), that
    from now on every change you save is copied there automatically, that each
    app they built also has a private copy of its own (name them, with their
    URLs) and what one holds if they ever share it ("Giving someone access to
    a dev repository" in `references/app-dev-repositories.md`), that the files
    in their workspace folders (uploads, notes, app data) are protected by a
    separate backup rather than this one, and that if the connection drops the
    copy catches up on its own. No commits, pushes, hooks, or gateways in the
    message.

## App dev repositories

An app can have a private repository of its own, `<name>-dev`, which
`uv run --no-sync app-install link <name>` creates and the service keeps
current. Before you link an app, give one app a repository without syncing
the workspace, let the user add someone to one, or act on an app's `state` in
the status, read `references/app-dev-repositories.md`.

## Status

`uv run --no-sync github-sync status` prints config + the service's latest status
(visibility, errors); `supervisorctl status github-sync` shows the
process; logs are at `/var/log/supervisor/github-sync-*.log` and
`/tmp/github-sync.log`, hook output at `/tmp/post-commit-push.log`. Explain
findings in plain language. A GitHub call refused with `Request not
permitted by the user.` is about that endpoint, not a missing grant: read
`references/permissions.md` ("After the grants") before you re-request
anything. If `is_push_allowed` is false, the repo is public
or unverifiable -- tell the user to make it private again; sync resumes
automatically. Each app's repository is reported under `service.apps` (each
`state` is in `references/app-dev-repositories.md`); one app's trouble never
stops the workspace's sync or another app's.

## Repair (workspace recreated from a synced repo)

A workspace created from a previously-synced private repo inherits the
service's program file, but not the gitignored `data/system/github_sync.toml`,
the latchkey permissions, or the container-local wiring. To repair: re-write
the config file (step 5), then run step 2 (permission requests); the service
self-heals within a tick (re-wires git). Verify with "Status", or accelerate
with `uv run --no-sync github-sync wire-git`. Workspace data under `data/` comes back
via a restic backup restore, not via GitHub.

## Disable

Confirm with the user first, and ask separately whether to keep the remote
repo (recommend keeping it -- it costs nothing and preserves history).

1. `supervisorctl stop github-sync`, delete the `github-sync.conf` that
   step 9 copied into `system/supervisord.conf.d/`, then
   `supervisorctl reread && supervisorctl update`. Leave
   `system/libs/github_sync/github-sync.conf` in place.
2. `uv run --no-sync github-sync unwire-git` (removes the gateway git config and the
   hooks path -- auto-push stops).
3. Delete `data/system/github_sync.toml`.
4. If the user chose to delete the remote repo:
   `latchkey curl -s -X DELETE https://api.github.com/repos/<owner>/<repo>`
   (covered by the `github-write-all` granted at enable). If the grant has
   since been revoked, do not re-request it just for this -- point them at
   the repo's GitHub settings page to delete it themselves.
5. Commit the removal. Note that this commit is NOT auto-pushed (the hook is
   inert again).

The apps' dev repositories stay on GitHub: see "When sync is disabled" in
`references/app-dev-repositories.md`.
