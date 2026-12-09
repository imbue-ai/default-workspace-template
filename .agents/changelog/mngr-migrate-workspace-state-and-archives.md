`migrate-workspace` counts every deleted chat and leaves more of the old workspace's own machine and runs behind:

- The oldest deleted chats' archives, which hold a transcript but no manifest or `data.json`, are read from their `<name>--<agent id>` folder name, so the inventory counts and lists them with the others instead of marking them unreadable.

- The data copy also leaves behind the old workspace's background-worker and harden-pass task files (`data/.tasks/launch-task/`, `data/.tasks/harden/`) and the worktrees of its careful app edits (`data/.tasks/critical-live/`).

- The data copy leaves the old workspace's `data/.state/` behind, apart from the entries that record a choice the owner made: the update settings, skipped version and dismissed update rows, the timezone, the routines' switches, schedules and history (without the old machine's run in flight, which the new `scrub-carried-state` command drops), the scheduled jobs' history and the caretaker's permissions. The lead's inventory now runs the new `state-entries` command, which sorts the old workspace's entries into brought over, left behind, and ones nobody has classified yet, and asks the user about each of the last before the copy. The summary names the left-behind state (app registry, desktops and layouts, screen and terminal records, update runs) as excluded by design.
