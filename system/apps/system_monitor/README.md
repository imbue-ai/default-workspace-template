# system-monitor

The System Monitor app: how much CPU, memory and disk this workspace is using,
on one page with an overview, a view per resource and a view of the user's
apps, refreshed every five seconds. The design is `docs/system/specs/system-monitor.md`.

- **Overview** (`/`): three tiles, CPU as a share of the cores, memory and
  disk as a share of their totals, the first two with the last 10 minutes
  drawn under them; each opens its view. Then what is using the workspace
  (the breakdown below, with CPU and memory columns), and the recent events:
  the programs the memory guard stopped and the busy stretches of the last
  24 hours, newest first.
- **CPU** (`/cpu`): the share of the cores in use and the number of processes
  running, a chart over 10 minutes, an hour or a day, what is using the CPU (the breakdown sorted by share; a
  chat's share includes whatever it is running), and the busy stretches.
- **Memory** (`/memory`): what the Memory & disk page showed: used out of
  total, the memory guard's 90% mark on the bar and the chart, a note from
  80% used naming the largest kind of memory the user can free, the
  breakdown, and the stops with their commands behind a Details toggle.
- **Disk** (`/disk`): used out of total as the workspace can use them
  (a local docker workspace's volume has no quota of its own, so this is the
  laptop's disk; on a cloud machine, free is the smaller of the room left under
  the machine's disk quota and the disk's own free space); "See what's using the
  disk", which measures the disk only when asked (walking it is slow under
  gVisor and the figures go stale at once): workspace files with the folders
  under them, uploads, each app's data, each package cache, the chats, logs
  and settings kept in the home folder beside the workspace's files (with the
  folders under them), and everything else (the system software, including
  the venvs, and the rest of the machine's disk), as of when
  it ran; and the state of the backups (read from the backup service's events
  and settings, never by running restic), with a link to that service's README.
- **Apps** (`/apps`, reached by "Manage your apps" under the overview's
  breakdown): the apps the user built or installed, each with what it holds
  in memory while it runs and what its folder and its saved data take on
  disk (`apps.py`; one `du` reused for a minute), and an Uninstall button
  that asks first, then starts a chat that removes the app. The built-in
  apps are not listed.

Moving between views is a plain navigation, so the shell reopens a window on
the view it was on.

**What's using the workspace** (`usage`): chats on any agent type (claude,
codex, pi), each with whatever it is running, found through oom_priority's
agent-pid registry; each chat's code helpers (the language servers it starts, under
a grey hint that says what they are), and its tests and code checks
(`pytest`, `pyright`, `mypy`, `ruff`, `ty`, each with everything under it), as
rows of their own; the workspace's own programs (chat app,
desktop, built-in apps, background services, each listed under the Workspace
row by the name its registry row or `programs.PROGRAM_NAMES` gives it, with
each browser on the Screen its own item ("Browser", or "Browser (<name>)"
when there are several) apart from the Screen's service that starts them;
what none of them started is "SSH access", "Internal system" or "Other" by
its command); and the apps the user built.
Which processes belong to which is `oom_priority.processes`' answer, shared
with the workspace memory command
(`system/services/oom_priority/bin/workspace_memory.py`), so a row here and a
row there are the same processes with the same figure. The Screen's item holds
its service and the stack its Quit ends. A row with nothing under it (Code
helpers, Tests and checks, Your apps) is left out until something runs there.

- Where the kernel reports each program's own memory
  (`/proc/<pid>/smaps_rollup`, or under gVisor, which has no rollup,
  `/proc/<pid>/smaps`), each row holds its programs' anonymous
  memory: what they made for themselves, which is what stopping them frees
  (the file pages they map are cache the kernel drops under pressure, and the
  memory guard's figure of what is in use leaves them out too). The shared
  memory segments programs map (Chromium's buffers, the display's) are
  counted once in a Shared row, the files in the scratch space (`/tmp`) are a
  Temporary files row, and the rest of the memory in use (the kernel,
  programs this app cannot inspect) is a System row. The rows add up to the
  memory in use (`usage.exact_usage`). gVisor reports every page as private,
  so its `Pss` equals its `Rss` and is not read; the Shared row there counts
  each segment (a memfd, a `/dev/shm` file, a System V segment) once, at the
  largest resident size any process that maps it reports
  (`oom_priority.processes.read_smaps`).
- Where neither file can be read, only resident sizes are available, and each is
  scaled down by one factor until the rows add up to what is in use less the
  scratch space, with a System row for whatever the programs do not account
  for (`usage.scaled_usage`). The page then says the values are approximate.
  Resident size counts every file a process maps in each process that maps it
  (Chromium's binary in every one of its processes), so these rows lean toward
  the programs with many processes.
- The Temporary files row appears only where `/tmp` is a tmpfs (every workspace
  today), since only then are its files held in memory; it shows its size
  limit, and an info popup explains what it is.
- Each row's CPU is the sum of the sampler's per-process shares (below) over
  the row's processes, rolled up by the same owner walk as memory; a process's
  share includes the children it has reaped, so a finished test run lands
  with the chat that ran it. The System row's share is what the other rows
  fall short of the whole (the sampler leaves the smallest shares out of its
  file), so the column adds up to the tile.

**Stopping things**: every chat, worker, chat's code helpers and tests, app
the workspace may quit and browser in the breakdown ends in a Stop button (shown
while the pointer is over the row, and always on a touch screen) that asks
before it acts. Each is stopped through `oom_priority.stopping`, the same path
and the same rule the workspace memory command's `stop` takes: a chat or a
worker by ending its processes at once, which frees their memory without
costing any (the next message starts a chat again; the memory command's
`cleanup`, which the Caretaker's nightly check also runs, later records each
the way its owner does, a worker as stopped on purpose so its lead does not
restart it), a chat's code helpers or its tests by signal (the chat starts its code helpers again
when it needs them; a stopped test fails), an app by quitting every app on its
program through the shell, which closes its windows (a window left open would
start it again on its next request; opening the app starts it), and a browser
through the Screen service, which keeps its tabs. Something in use (a busy chat
or worker, a test, the Screen or its browser while an agent drives it) is
refused the first time with what it is doing, and the cell asks again ("... Stop
it anyway?") before it stops it; the main chat is refused outright, since the
chat app starts it again. Which apps can be quit is the memory command's rule
(`oom_priority.app_registry.is_stoppable_app`), so a built-in app such as Files,
and the Screen, have a button too. The workspace's other programs have none:
nothing here can stop the chat app, the desktop, or a service.

**The resource sampler.** CPU and the graphs come from the `resource_sampler`
program beside the memory guard (`system/services/oom_priority`), which walks
`/proc` every 5 s and writes under `data/.state/system-monitor/`: the latest
reading with each process's share and the last 10 minutes (`recent.json`), a
day of minute averages (`history.jsonl`), and the busy stretches, CPU above
90% for at least two minutes, with the chats and programs that caused them
(`events/cpu_stretches/events.jsonl`). The app reads those files (`cpu`) and
writes nothing. A reading older than 30 s counts as none: the graphs say "No
readings yet" and the CPU column shows dashes.

**Programs stopped to free memory** (`stops`): each stop the memory guard
(earlyoom, see `system/services/oom_priority/`) recorded in the last 24
hours: when, and what it was in plain words, with the exact command behind a
Details toggle. The description and command come from pairing each record in
the shed ledger with the guard's own log line for it; a stop the log no
longer has keeps a plainer description and no Details.

The data comes from `/proc`, supervisord's control socket (through
`supervisord_client`), the app registry, the chat records under
`~/.mngr/agents/`, oom_priority's agent-pid registry and shed ledger,
earlyoom's log (`programs` and `stops`), the sampler's files, and the backup
service's events (`backups`).

The app keeps its own overhead low: running programs come from supervisord's
control socket, with no `supervisorctl` process started, every open window
shares one snapshot taken at most every 4 seconds (`stats.SharedSnapshot`), the
stop history and the guard's log are read only from their last 256 KB and 1 MB
and only again once they change (on a stop), the page is sent only the fields
it shows, and a hidden window stops polling. The on-demand disk walk runs one
`du` per row (one per app directory, and the system software behind
"Everything else") on a thread, at most one walk at a time
(`disk.DiskScanner`).

Stops are paired with the guard's log lines newest first, on pid and process
name. The log is rotated and the ledger is not, so the oldest stops lose their
lines. Taken in that order they find none, so a later stop's line that reused
their pid can never mislabel them; they keep a plainer description with no
command.

One known limit: code helpers (language servers) and checks are recognised by their command
lines (`oom_priority.processes.LANGUAGE_SERVER_MARKERS` and `CHECK_PROGRAMS`); one
not in those counts under the chat or program that started it.

The app describes its own HTTP API at `GET /api/schema` (the manifest's
`api_schema_path`), an OpenAPI document built from its routes by
the app SDK (`imbue.app_sdk`): `/api/stats` (the overview's reading),
`/api/history?span=1h|24h` (the longer graphs), `/api/disk` (the disk view),
`POST /api/disk/scan` (start the walk), `/api/apps` (the Apps view), and
`POST /api/stop` (a Stop button's request).

The page is a Mithril frontend (`frontend/`, a member of the npm workspace at
`system/package.json`) built from the shared components of
`system/libs/workspace_ui` and the design system's roles, so it follows the
workspace's theme and color; `npm run build` in `system/` writes it into
`src/system_monitor/static/`, which the app serves at every view's path (and its
bundle under `/assets/`), and its tests run with `vitest run`. The graphs' inks
encode which resource they show, so they are steps of the colour families in
`tokens.css` rather than roles: CPU the accent family, memory the primary (the
workspace colour's own), and the disk the neutral.

Served on port 8040 by the `system-monitor` program.
