# Verifying the migration (SKILL.md Step 8)

Run this once the worker's branch is merged and supervisord has loaded the
program files it brought.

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

## Bring the desktops across

Do this once the checklist is done. It rearranges the user's screen at once,
so tell them first that their old desktops are about to replace this one's.

```bash
uv run --no-sync .agents/skills/migrate-workspace/python/migrate_workspace_skill/migrate_workspace.py restore-desktops \
    --ssh-host <host> --ssh-port <port> --ssh-user <user> \
    --repo-root <repo_root>
```

It replaces this workspace's desktops with the old one's: each desktop with
its name, colour, icons, wallpaper and windows, and the desktop made for each
visitor, still theirs. Where each person had their windows comes too, to one
browser per person: the browser the user is on now switches to it straight
away, and someone with no browser here yet gets it on the first one they open
this workspace with in the next 90 days. Every later browser starts as a new
one does, so layouts do not look synced between devices. `--dry-run` prints
the plan without changing anything.

- **A chat's window** shows the chat recreated from it, so this runs after
  the chats are recreated. With chat windows to follow and no chat recreated
  yet, it stops with `chats_not_recreated` and changes nothing.
- **A terminal's window** opens a fresh terminal, since its session did not
  come over.
- **`left_behind`** goes in the summary: a window of an app not installed
  here, or of a chat that was not brought over, an icon for something not
  here, a visitor whose desktop was gone, a theme not installed here (worn as
  the standard one).
- **`not_carried`** means there was nothing to bring: an old workspace with
  no desktops. Then open the migrated **apps** as windows in default
  positions instead (`uv run --no-sync workspace-layout open <name>`), and do
  **not** open the recreated chats: there can be many, and a wall of windows
  is worse than none.

## The AI-integration review

For each `ai` finding of the audit scan: rewrite the call site onto the
credential resolver (`read_workspace_ai_credentials()` in
`.agents/skills/use-ai-integration/python/use_ai_integration_skill/claude_p.py`),
and re-snapshot the credential where the answer is unambiguous. **Ask the
user whenever billing is at stake**: a copied API key in a subscription-auth
workspace silently bills full API rates, so that case is always a question.
The `use-ai-integration` skill has the rest.

## Latchkey grants

Step 5 filed the migrated call sites' grants. Confirm each one landed, and
re-request only a scope the audit missed. Never ask again for a permission
you have been told was granted.

## Old GitHub sync

If the source had it enabled (a `github_sync.toml` and an `origin` pointing
at a private repo), say so plainly and offer to run `github-sync` fresh
against a **new** private repo here, leaving the old repo untouched as an
archive. Never repoint this workspace at the old repo.
