- The backup summary is read through the `workspace_backups` library, the reader the shell's backup routes use, from the events directory the backup service publishes.

- A workspace that was stopped and has just started reads "up to date" from its last success rather than "stale": a backup is overdue only once the service has run two intervals without a success.
