# Closing out (SKILL.md Step 9)

## Write the summary

Write it to `data/documents/migration-summary.md`, so it outlives the
conversation, and tell the user the same thing in plain language. It names
four things:

- **What came over**, including which account was the old workspace's
  default (the worker's report names it), and the desktops: each of the
  user's other devices picks up its old arrangement the first time it opens
  this workspace.
- **What's new** to the user's work in the release it moved to: the update
  checks' "what's new" digest, and each app setting a conversion dropped,
  such as an app that was switched off and now runs while its window is
  open. For a `pre-declutter` source, read
  `references/pre-declutter-layout.md` ("Capabilities that did not exist
  then") for what else to tell them.
- **What needs attention and why**: each app the checks left a follow-up,
  each rebuild-only setting, each unmerged branch, each window or icon the
  desktops left behind, the terminals that came back fresh, whether this
  workspace's backups are on, and what sharing needs (below).
- **What was deliberately excluded by design**, each with its one-line
  reason: the backup and tunnel secrets, the old workspace's published share
  and its grantees (this workspace is shared, and admits people, from its own
  Share panel), the old workspace's services agent, the template machinery,
  and what the old workspace's programs kept about that machine (its app
  registry, its screen and terminal records, its update runs). Never let an
  exclusion read as an oversight.
  `references/data-left-behind.md` has the reason for each file the data
  copy left behind.

## Say what sharing needs

The old workspace's sharing address stays with it, so every link to it stops
working once it is stopped: a bookmark, an icon on a phone's home screen, a
link the user sent someone. You cannot read whether the old workspace was
shared, or with whom, so say this for the user to act on if it was:

- sharing is turned on here from the Share panel;
- each person it was shared with is invited again there, and needs the new
  link;
- each home-screen icon is added again (the `use-from-phone` skill).

Visiting agents you can list, from the old workspace's root over the SSH
session:

```bash
ssh -i /tmp/mind_key -p <port> <user>@<host> 'cd <repo_root> && uv run --no-sync agent-access list --json'
```

Their admission stayed with the old workspace too. Name each one it lists,
for the user to invite here from Imbue Studio.

## Record it in the ledger

Append one line under a `## Migrations` section of `docs/VERSION_HISTORY.md`
(create the section after `## Workspace` if absent), matching the existing
line shape: the note padded to width 26, but never fewer than two spaces
before the sha (a long workspace name pushes its sha right; it never lands
flush against it), ending in a 7-char sha. The sha is **this migration's own
commit in this workspace**.

```
- <today, YYYY-MM-DD>  migrated from <name>       <7-char sha>
```

Then stage that one file **by name** and commit it; never `git add -A`.

## Offer the old workspace's disposition

Recommend the user look things over themselves first, not rely on the
checklist alone. Then offer:

- **Stop it** (`POST .../<OLD>/stop`): the safe default, and everything stays
  recoverable. The lifecycle grant from Step 2 covers it.
- **Destroy it** (`POST .../<OLD>/destroy`): only on explicit confirmation,
  and only after a fresh backup you have confirmed succeeded. This is the one
  point that needs `minds-workspaces-destroy`: file the request for it (one
  verb, the old workspace as its target) when the user chooses this, and end
  your turn until it is granted.

Leave the workspace **names** alone: renaming is the user's business, and
they can do it from the app.

## Tear down

Destroy the worker:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name migrate-workspace
```

Its terminal report is already archived under
`data/.tasks/migrate-workspace/reports/consumed/` by the `await` that printed
it. Close the tracking ticket last, as its own tool call.
