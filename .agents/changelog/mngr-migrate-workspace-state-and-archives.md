`migrate-workspace` counts every deleted chat and leaves more of the old workspace's own machine and runs behind:

- The oldest deleted chats' archives, which hold a transcript but no manifest or `data.json`, are read from their `<name>--<agent id>` folder name, so the inventory counts and lists them with the others instead of marking them unreadable.

- The data copy also leaves behind the old workspace's background-worker and harden-pass task files (`data/.tasks/launch-task/`, `data/.tasks/harden/`) and the worktrees of its careful app edits (`data/.tasks/critical-live/`).

- The lead's inventory runs the new `state-entries` command, which sorts the old workspace's `data/.state/` entries into brought over, left behind (the ones known to be that machine's own), and ones nobody has classified yet. The lead asks the user about each of the last before the copy, and the worker copies the ones they chose. So a kind of state nobody has sorted reaches the user as a decision, and is neither copied nor lost unnoticed.

- The data copy also brings the scheduled jobs' history (`jobs/`, which `routines migrate-cron` reads) and what the owner allowed the caretaker, with its logs (`caretaker/`). A routine's state arrives without the chat it ran in on the old machine, as well as without its run in flight.

- The summary names the left-behind state (app registry, desktops and layouts, screen and terminal records, update runs) as excluded by design.
