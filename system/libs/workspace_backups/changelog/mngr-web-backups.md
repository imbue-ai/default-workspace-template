- New library: what a workspace reads and does of its backups once they are set up, apart from the backup service's own code so that it keeps working when the desktop app puts an older or a newer service in place.

- `runs` answers how the backup runs stand (`RUNNING`, `OUT_OF_STORAGE`, `FAILING`, `NONE_YET`, `UP_TO_DATE`, `STALE`, with the last success, the last failure and what the newest failure said, credentials redacted), from the service's event log, and asks the service for a backup now. A workspace that was stopped does not read stale on starting: a backup is overdue only once the service has run two intervals without a success.

- `settings` reads and writes how often backups run (`backup_interval_seconds` of `data/system/backup.toml`, from 15 minutes to 7 days), and holds the edit of a root key of that file that the verification flag also uses.

- `snapshots` lists the workspace's backups, newest first, and keeps the list until a backup ends or the credentials change.

- `export` (the `backup-export` command) writes one backup to its output as a zip, restoring it a batch of at most 256 MiB at a time into a scratch space outside the backup, so a backup of any size is downloaded with a bounded amount of disk and memory. `exports` reserves and runs one export at a time for the shell, and removes its scratch space when it ends or its reader goes away.
