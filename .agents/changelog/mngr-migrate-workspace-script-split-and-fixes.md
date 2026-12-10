`migrate-workspace`'s script is split into a module per subject, with no change in what any subcommand does. `migrate_workspace.py` (1,930 lines) keeps the command line, at the same path, with the same subcommands and options; each subcommand now lives beside the functions it wraps, in `source_layout.py`, `source_git.py`, `data_copy.py`, `source_agents.py`, `agent_recreation.py`, `app_ports.py`, `scheduled_jobs.py`, `audit_scan.py` or `package_conversion.py`, over `source_ssh.py` (reaching the old workspace) and `checkpoints.py` (recording results). The tests are split the same way, one `_test.py` per module.

`migrate-workspace` brings the old workspace's data and chats over more faithfully:

- The old workspace's data is copied into this workspace's checkout by a new `migrate_workspace.py copy-data`. Before this, the skill gave an `rsync` into `data/` of whichever folder it was run from, which for the migrator is its own worktree: git ignores `data/`, so a merge of the migrator's branch carried none of it. `copy-data` keeps every file already here and reports as `kept_here` the ones whose contents differ on the old workspace, for the migrator to decide.

- Of the old workspace's machine state (`data/.state/`), `copy-data` brings only what the user chose (the time zone, the update settings and the skipped version, the shell's avatar, tour and gauge choices, what they allowed the caretaker) and what their routines and scheduled jobs have run. A routine's state arrives without its run in flight or the chat it ran in on the old machine. Before this, everything there came over but a short list of excluded files, so a state file of any program not on that list was read here as this workspace's own. The `data-excludes` subcommand is gone: `copy-data` owns the copy.

- The lead's inventory runs the new `state-entries` command, which sorts the old workspace's `data/.state/` entries into brought over, left behind (the ones known to be that machine's own), and ones nobody has classified yet. The lead asks the user about each of the last before the copy, and the worker copies the ones they chose. The summary names the left-behind state as excluded by design.

- The data copy also leaves behind the old workspace's background-worker and harden-pass task files (`data/.tasks/launch-task/`, `data/.tasks/harden/`), the worktrees of its careful app edits (`data/.tasks/critical-live/`), and the chat app's files that point at chats by id (`main_chat.json`, `auto_opened_chats.json`, `last_messaged.json`, `last_replied.json`), which name none of the recreated chats.

- The oldest deleted chats' archives, which hold a transcript but no manifest or `data.json`, are read from their `<name>--<agent id>` folder name, so the inventory counts and lists them with the others instead of marking them unreadable.

- The close-out tells the user that links to the old workspace (bookmarks, home-screen icons, links sent to others) stop working once it is stopped, what to do about each, and which visiting agents the old workspace had admitted.

- What the script records under `data/.tasks/migrate-workspace/`, the recreated-chats ledger included, is written in this workspace's checkout wherever the script is run from (`--local-repo-root`, now accepted by every subcommand). The skill tells the migrator that everything git ignores goes to the checkout, and puts the update checks' scratch there.

- Chats from the old workspace's checkout are recreated in this workspace's checkout. Before this, they landed in the migrator's own worktree, and their transcripts were filed in the same folder as the migrator's own session, so cleaning up those chats could delete the migration chat's history. `recreate-agents` now always passes `--from`, using the new `--local-repo-root` (default `/home/user/workspace`) for chats from the checkout. `list-agents` names each chat's folder under `/home/user`, not the volume path `/home/user` links to (`/mngr-vol/home`), so the inventory no longer reads every chat as having worked outside the checkout.

- A recreated chat keeps its labels, except the ones tied to the old workspace (its chat's membership, the workspace's id, the routine it ran) and the ones recreation sets itself. Before, it kept only its creation label and project, so a chat an app of the user's made (an assistant app's own chat, labelled `assistant=true`) came back without the label the app finds it by. `list-agents` reports such a chat's `role_labels`, the worker finds the create template its app passes and lists it in the chat's `extra_templates`, and `recreate-agents` stacks it after `chat`, so the chat also keeps its role and system prompt.

- Chat rooms are recreated, where before the create failed. A room comes back with its transcript, on no account, and running, created the way the chat app creates one.

- Recreated chats keep their titles. A chat that only ever ran on one agent also keeps its per-chat records (who wrote each message, naming, autocompact and fast-mode settings), copied to its new id; the records of a seeded or handed-off chat, or one whose account switch had not finished, stay where they were, and the ledger says so.

- The skill gives the command for copying app folders, leaving each `.venv` link behind, which arrived dangling and failed every app's first `app-install verify`.
