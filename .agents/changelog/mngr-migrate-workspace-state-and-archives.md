`migrate-workspace` counts every deleted chat and leaves more of the old workspace's own runs behind:

- The oldest deleted chats' archives, which hold a transcript but no manifest or `data.json`, are read from their `<name>--<agent id>` folder name, so the inventory counts and lists them with the others instead of marking them unreadable.

- The data copy also leaves behind the old workspace's background-worker and harden-pass task files (`data/.tasks/launch-task/`, `data/.tasks/harden/`) and the worktrees of its careful app edits (`data/.tasks/critical-live/`).
