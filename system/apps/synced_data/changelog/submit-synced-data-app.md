New app: Synced data, a Studio-native view over the store the `datalib` skill keeps, with datalib itself kept out of sight. Its icon is a cloud with a download arrow.

- Shows the space each synced source takes on disk, plus "Other data" (everything in the store that belongs to no source), as a total beside a split bar.
- Each source's row shows whether it is syncing, up to date, paused or failed, and its last ten syncs (hover one for when it ran and how long it took).
- While a sync runs, its row shows the stage running now and how many items it has downloaded so far, read from the run log (`system/runs/runs.sqlite`); hover it for the stage count and the stage's own message.
- Clicking a failed source's "Didn't finish" status, or any of its recent syncs, opens that sync's log: the lines the sync wrote, errors only at first, with a chip per level (error, warning, info, debug, each with its count) turning that level on or off, Copy log and Download log, which saves the whole log as a text file (`GET /api/syncs/{request_id}/log` and `/log.txt`).
- A failed sync's log has "Debug in a chat", which starts a new chat with the error and where its record and log are.
- "Open folder" opens the synced data's folder in Files.
- "Sync now" on a row syncs that source, and "Sync all" syncs every source, by asking the running datalib server (`POST /api/requests`). A source already syncing is not started twice.
- Reads the store at `data/.mirrored-data` in datalib 0.61's shapes (steps named by `id`, a sync's work in `invocations` tied to its request), and the older shapes for syncs recorded before.
- Reads `config.toml`, `system/supervisor.sqlite` and `system/runs/runs.sqlite` read-only, and keeps the standard look under any workspace theme.
- "Add a source" starts a chat asking to add an account, and a chat button on each source's row starts one asking to change what it syncs. Each opens a new chat (the chat app's `new` launch path, through the shell's layout service, on the screen of whoever clicked), not the main chat: the page's `shell:start-with-text` runs the launcher's primary text action, which sends to the main chat. With nothing synced yet the page is the same page: 0 GB over an empty bar, and a "No sources yet" row.
- Starts at boot so it is listed, and the shell stops it while no window shows it (`stop_when_no_windows = true`).
