- The backup state names two more things: `runs`, how the workspace's backup runs stand (null until backups are set up), and `settings`, how often they run.

- The edit of `data/system/backup.toml` that sets the verification flag moved to the new `workspace_backups` library, which this one now uses; the flag reads and writes as before.
