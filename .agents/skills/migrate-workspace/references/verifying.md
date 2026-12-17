# Verifying the migration (SKILL.md Step 8)

Run this once the apply has landed the worker's branch (exit `0`).

## The checklist

Each item is a check, not an assumption:

- **Every migrated app opens and shows the user's own data**, not an empty
  state. Open it and look. An app that will not come up gets a **bounded**
  repair attempt (read its stderr log, fix the obvious break, retry once or
  twice); whatever is still broken becomes an explicit summary item naming
  what you tried.
- **Every migrated skill is recorded against the skill checks, then loads.**
  `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py --stamp`
  adds an exemption to each skill that fails one and changes nothing else.
  Commit the result, and never restructure a migrated skill to pass. Then
  `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name>`
  prints `ok` for each.
- **The data is present** at its new locations, including
  `data/.secrets/anthropic.env`.
- **Every user-created dependent of a global-dependency bump works live.**
  The worker's impact analysis names each one it could not exercise in its
  worktree (a toolchain the move to this release upgraded). Run it here, and
  fix what broke as an update's lead does after its apply.
- **Every recreated chat renders its history**, on the account the chat ran
  on. The chat app shows it; a chat on the wrong account was recreated before
  its account folder arrived.
- **Nothing shifted on the source** during the copy, if the user declined
  quiescence: re-run the baseline diff with `--refresh` and re-sync anything
  it adds, the data by running the `copy-data` command of
  `references/worker.md` ("2. Data") again.
- **This workspace is backed up.** `uv run --no-sync host-backup-now
  --timeout 600` here must report `restic_backup_succeeded`. A tick skipped
  for missing secrets means this workspace has no backups configured, which
  the user turns on from the desktop (its Backups settings) before the old
  workspace is stopped, since until then the old one's backups are the only
  copy.

## Open the apps, and offer the old desktops

Once the checklist is done, open the migrated **apps** as windows in default
positions (`uv run --no-sync workspace-layout open <name>`), and do **not**
open the recreated chats: there can be many, and a wall of windows is worse
than none.

The old workspace's desktops and window layouts stay behind
(`references/data-left-behind.md`), so offer to lay them out here again. On a
yes, tell the user it will rearrange their screen, then read the old desktops
over SSH (`data/.state/system_interface/desktops.json`, and the newest layout
file of each desktop under `placements/<desktop id>/`) and rebuild them with
the `manage-desktop` skill: create each desktop, open each window that was
open there, and place it as it was. A chat's window opens the chat recreated
from it (the worker's recreate ledger maps old chat ids to new ones); a window
of an app or chat that did not come over is named in the summary. Never copy
the old desktop files into this workspace: its desktop reads them live, and
they name browsers and chats that do not exist here.

## The AI-integration review

For each `ai` finding of the audit scan, rewrite the call site onto the
`ai_integration` library (`system/libs/ai_integration`; the
`use-ai-integration` skill says how a skill or an app adds it): a model call
onto `complete()` or `run_task()`, and code that reads the credential itself
onto `ai_integration.harnesses.claude.runner.read_workspace_ai_credentials()`. Re-snapshot
the credential where the answer is unambiguous. **Ask the user whenever
billing is at stake**: a copied API key in a subscription-auth workspace
silently bills full API rates, so that case is always a question. The
`use-ai-integration` skill has the rest.

## Latchkey grants

Step 5 filed the migrated call sites' grants. Confirm each one landed, and
re-request only a scope the audit missed. Never ask again for a permission
you have been told was granted.

## Old GitHub sync

If the source had it enabled (a `github_sync.toml` and an `origin` pointing
at a private repo), say so plainly and offer to run `github-sync` fresh
against a **new** private repo here, leaving the old repo untouched as an
archive. Never repoint this workspace at the old repo.
