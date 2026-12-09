`migrate-workspace` counts every deleted chat and leaves more of the old workspace's own machine and runs behind:

- The oldest deleted chats' archives, which hold a transcript but no manifest or `data.json`, are read from their `<name>--<agent id>` folder name, so the inventory counts and lists them with the others instead of marking them unreadable.

- The data copy also leaves behind the old workspace's background-worker and harden-pass task files (`data/.tasks/launch-task/`, `data/.tasks/harden/`) and the worktrees of its careful app edits (`data/.tasks/critical-live/`).

- The data copy leaves the old workspace's `data/.state/` behind, apart from the entries that record a choice the owner made (the update settings and skipped version, the timezone, the routines' switches and history, the caretaker's permissions). The new `state-entries` command sorts the old workspace's entries into brought over, left behind, and ones nobody has classified yet, which the worker reads, decides on and names in its report.
