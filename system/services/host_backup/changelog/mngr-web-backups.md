- The README's "Stable contract" names what the new `workspace_backups` library reads of this service, which every release keeps from now on: the file that names its events directory, the event members that library reads, `backup_interval_seconds` in `backup.toml`, and that a change of `backup.toml`'s modification time starts a tick. No code of the service changed.

- The README's opening sentence says what the service backs up: `/home/user`.
