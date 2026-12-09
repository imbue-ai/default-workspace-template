New app: Synced data, a Studio-native view over the store the `datalib` skill keeps, with datalib itself kept out of sight.

- Shows the space each synced source takes on disk, plus the shared Document Index, as a total and a split bar.
- Each source's row shows whether it is syncing, up to date, paused or failed, and its last ten syncs (hover one for when it ran and how long it took).
- "Sync now" on a row syncs that source, and "Sync all" syncs every source, by asking the running datalib server (`POST /api/requests`). A source already syncing is not started twice.
- Reads `config.toml` and `system/supervisor.sqlite` read-only, and keeps the standard look under any workspace theme.
- With nothing synced yet, the page says how to start ("Sync my Slack" in a chat).
- Starts at boot so it is listed, and the shell stops it while no window shows it (`stop_when_no_windows = true`).
