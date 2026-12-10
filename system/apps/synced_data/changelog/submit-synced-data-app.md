New app: Synced data, a Studio-native view over the store the `datalib` skill keeps, with datalib itself kept out of sight. Its icon is a cloud with a download arrow.

- Shows the space each synced source takes on disk, plus the shared Document Index, as a total and a split bar.
- Each source's row shows whether it is syncing, up to date, paused or failed, and its last ten syncs (hover one for when it ran and how long it took).
- While a sync runs, its row shows the stage running now and how many items it has downloaded so far, read from the run log (`system/runs/runs.sqlite`); hover it for the stage count and the stage's own message.
- Clicking a failed source's "Didn't finish" status, or any of its recent syncs, opens that sync's log: how each stage ended, the error, and the lines the sync wrote, errors only at first with a Show picker for warnings, info and debug (each with its count), a failed stage's error box jumping to where the stage said it in the log, and Copy log and Download, which saves the whole log as a text file (`GET /api/syncs/{request_id}/log` and `/log.txt`).
- A failed sync's log has "Debug in a chat", which starts a chat (the shell's `startWithText`) with the error and where its record and log are.
- The Document Index has its own row, with its size and whether it is updating; it has no sync button, since every source sync updates it.
- "Open folder" opens the synced data's folder in Files.
- "Sync now" on a row syncs that source, and "Sync all" syncs every source, by asking the running datalib server (`POST /api/requests`). A source already syncing is not started twice.
- Reads the store at `data/.mirrored-data` in datalib 0.61's shapes (steps named by `id`, a sync's work in `invocations` tied to its request), and the older shapes for syncs recorded before; a search index left on disk with no step updating it shows as "Old search index (no longer updated)".
- Reads `config.toml`, `system/supervisor.sqlite` and `system/runs/runs.sqlite` read-only, and keeps the standard look under any workspace theme.
- With nothing synced yet, the page says how to start ("Sync my Slack" in a chat).
- Starts at boot so it is listed, and the shell stops it while no window shows it (`stop_when_no_windows = true`).
