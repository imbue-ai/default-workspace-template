# The inventory and the audit (SKILL.md Step 5)

What the baseline diff does not list, the scans to run, what to put to the
user in one message, and the grants to file before dispatch.

## What the baseline diff never lists

The diff is **authoritative but verifiable**. Check it against the source
tree: walk the source's own directories for anything the diff would not see,
and resolve every entry the script flagged `is_ambiguous`. Those are places
the old tree collapsed a distinction this one makes, and only reading the
file settles it. For a `pre-declutter` source,
`references/pre-declutter-layout.md` has the alternatives each one chooses
between.

Two kinds of content are never in it, and a migration regularly needs both:

- **Gitignored files inside the checkout** that the user's creations depend
  on, such as a supervisord drop-in the user generated under
  `system/supervisord.conf.d/` or a config an app wrote beside itself. `git
  -C <repo_root> status --ignored --short` on the source names them, and
  every one has to be decided: brought over, or named as left behind.
- **Directories outside the checkout.** The user's own clones and worktrees
  live under their home, not under the repo, and the apps that serve from
  them break here without them. List the top-level home directories, hidden
  ones included, with `du -sh <home>/*/ <home>/.[!.]*/ 2>/dev/null` over the
  SSH session (`<home>` is the checkout's parent, `/home/user` on a `current`
  source). Set aside the ones the template or the harnesses own, which this
  workspace has its own of: compare with `ls -A <home>` here (the checkout
  itself, `.mngr`, `.minds`, `.cache`, `.claude`, `.local`, `.config` and the
  like). The rest go to the user in the inventory, with their sizes, so they
  say which come over, to the same paths here, where anything that references
  them expects them. A hidden directory is as likely to be the user's as a
  visible one: a tool they set up keeps its sign-in and settings in one.

## The scans

```bash
S="--ssh-host <host> --ssh-port <port> --ssh-user <user>"
M=".agents/skills/migrate-workspace/python/migrate_workspace_skill/migrate_workspace.py"
uv run --no-sync $M list-agents        $S --host-dir <host_dir> --accounts-dir <home>/.minds/accounts
uv run --no-sync $M classify-branches  $S --repo-root <repo_root>
uv run --no-sync $M list-ports         $S --repo-root <repo_root>
uv run --no-sync $M list-jobs          $S --repo-root <repo_root>
uv run --no-sync $M state-entries      $S --repo-root <repo_root> --layout <layout>
uv run --no-sync $M audit-scan         $S --paths-from /tmp/baseline-paths.txt
```

Write `/tmp/baseline-paths.txt` from the baseline diff's entries, prefixed
with the source's `repo_root`. Each result is checkpointed under
`data/.tasks/migrate-workspace/`, so a re-run serves the cached scan; pass
`--refresh` to re-read the source. Read each result's `caveat` field: it
names what that scan does *not* settle.

## What to put to the user

One message with the whole picture:

- **Their creations**, in plain terms: the apps, skills, documents and data
  coming across, and anything you could not classify.
- **What lives outside the checkout**, each with its size, and the gitignored
  files the creations depend on.
- **Collisions.** Agent names get a suffix and are only reported. **Apps,
  skills and ports stop and ask**: an app's program name and listening port
  are real wiring, and two apps cannot share either.
- **Unmerged branches.** Each carries work that is *not* in the migrated
  tree. Ask what to do with each one and its agent.
- **The chats**, by account. `list-agents` reports each agent's harness, the
  account it ran on and the folder it worked in. Say which chats come over on
  which account, which of them worked in a folder outside the checkout (they
  are recreated in that folder, so it has to come over first), and which
  agents are on a harness whose sessions the flow cannot enumerate, so they
  would come back empty. Say how many deleted chats there are
  (`deleted_count`): they come over as past conversations, not as chats, and
  any the user names comes back as a chat.
- **Billing-relevant AI decisions** (the `ai` findings, which Step 8 acts on)
  and any scheduled job whose purpose is unclear.
- **Anything in the old workspace's machine state no one has sorted**
  (`state-entries`' `unclassified`). Read each entry on the old workspace
  first, then say in a line what it holds and whether you would bring it:
  bring one only when it records something the user chose or made, not what
  a program keeps about that machine.

## File the migrated call sites' latchkey grants now

The `latchkey` findings name which third-party services the user's own
creations reach. Grants are keyed to the host, so none of the old workspace's
carried over. File **one batched permission request per scope** here, before
the user starts using anything, so no migrated app meets a denial the first
time they open it. Use the `type: "predefined"` permission request of the
`connect-external-service` skill: one call per scope, all of them
back-to-back, each with a rationale naming the creation that needs it.
