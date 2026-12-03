# Logs viewer: backend exploration

Started 2026-12-02. A working document for the generic system log viewer that would ship with the default workspace template. It holds the decisions made so far, findings, open questions, and (at the end) the full research report from the background exploration.

The design was worked out over several rounds of sketches; the prototype app (`system/apps/logs/`) is its current state.

---

## Decisions so far

**Audience.** Enterprise users of many shared workspaces who need tight control over who changed what. Not developers.

**Ground rule: the viewer shows logs exactly as written.**
- No rewording of messages, ever.
- No changing severity, ever. If a program labels a line "info", it stays "info".
- No merging several lines into one row.
- If a log says something wrong or unclear, that is a bug in the program that wrote it. The fix goes into that program's log output, not into the viewer.
- "Who did it" is shown only when a record itself names the person or agent (an agent's own conversation record, the author of a saved change, the chat app's record of who sent each message, who-changed-what events). Otherwise it is blank: never inferred, and never repeated from the source.
- Allowed: filtering, hiding (always with a visible note saying what is hidden), searching, charting, and showing times in whatever time zone the reader prefers.

**Layout** (the prototype's current state):
- **One search bar holds everything that narrows the list**, as tokens: a date range, people and agents, apps, "text" searches and ✦ questions. × or Backspace removes one. Typing offers two choices: Enter searches for the exact text (no assistant involved; matches are highlighted in the original lines), and Ask (Cmd+Enter) has an assistant turn the words into a filter, shown as a token with the assistant's plain restatement. A question may ask for things no filter can express. All tokens combine; each narrows the list further.
- **A "Filters" button opens a panel**, always on its top section: When (quick picks, a custom range; dragging on the chart sets the same thing), Who (people, agents, routines), App, and Show. No counts in the panel; the Results count and the chart show the effect of a pick. On/off is shown with check marks.
- **Show** is a checklist of kinds of line: errors and warnings, changes by people and agents (a best guess: the logs record what ran, not whether it changed anything), other things people and agents did, lines with no severity, info, debug, status pings. Its default, "important lines", hides info, debug and status pings. What Show hides is not a token: a quiet line under the bar says how many lines are hidden, with "show all" and "change".
- **Results:** a "Results" title with the total, then a bar chart of what the list shows (problems, changes, everything else; the legend sits under the chart's dates). Dragging across the chart sets the date range and zooms in; drag again to narrow further; "Zoom out" steps back. Hovering over a bar shows its time and counts after half a second. The chart scrolls away with the results.
- **The list:** grouped by day (the date sticks while scrolling, smaller than the Results title). Each row is only the time and the line's text exactly as written, coloured red or amber when the program marked it an error or warning. Clicking a row opens everything else inside it: when (with time zone), source, severity as written, who, type, where it was found, and the original record. A line that looks like it contains a secret is withheld whole, never rewritten, and can't be matched by text search.
- Rejected: a filter sidebar (too noisy), grouping events into stories, lanes per person (too noisy).

---

## The logging standard (for built-in apps and apps people build)

Decided 2026-12-02. Every program in the workspace, whether it ships with the template or is built later, logs the same way. The viewer and the collector never fix logs; they rely on this standard.

1. **Time: UTC, or a time with its own zone offset**, on every line. Details in the next section.
2. **Severity on every line.** Each line says how important it is (debug, info, warning, error, fatal). A line with no severity is a bug in the program that wrote it.
3. **No secrets in logs, ever.** Passwords, tokens, keys and similar must never be written to a log. Scrubbing is the job of the program that writes the log, not of the collector or the viewer. Writing a secret that is kept safely elsewhere (a vault, an environment variable) into a log file that many people can read is the bug itself.

**Found today (2026-12-02 scan).** The Screen app (the built-in remote desktop) writes session access tokens into its log in plain text: every connect and disconnect records a web address containing `?token=...` (8 lines over Dec 1-2, in a log anything in the workspace can read). That breaks rule 3 and needs fixing in the Screen app upstream. A full scan of every log location (program logs, agent transcripts, background command output, agent manager logs) found nothing else real: the other hits were image data inside agent transcripts that happened to look like keys, sample values in source code tests, and public site keys inside saved web pages. A sample-data copy the prototype made had captured the Screen tokens despite collector-side scrubbing (the scrubbing missed one field); it was deleted, which supports doing the scrubbing in the producing program.

How it gets enforced:
- One shared logging setup that the template's programs and newly built apps start from, with UTC times, severity and secret scrubbing built in, so following the standard is the default rather than extra work.
- The guide that agents follow to build apps requires it.
- Programs the template uses but doesn't write (the program supervisor, the web server's request lines, setup tools) are configured to follow it where they can, and listed as exceptions where they can't.

Backstop (decided 2026-12-02, keep it): if a line that looks like a secret still reaches the collector, the viewer withholds that whole line (allowed under the ground rule, because hiding is allowed and the text is never rewritten). It shows "1 line withheld: looks like a secret; the program that wrote it needs fixing" in its place, and the line goes on a list of program bugs to fix.

---

## New finding: every log must use UTC, or say its own time zone

**The problem.** Many programs write times with no time zone, for example `2026-12-02 11:35:10`. That is not one moment: read as Pacific it is 8 hours later than read as UTC. A viewer that merges logs into one timeline has to guess, and a guess is a change to the data, which the ground rule forbids.

**Evidence from this workspace.**
- The program supervisor's own log wrote UTC until the workspace restarted at 11:35am on Dec 2, and Pacific time after it, in the same file, with nothing marking the switch.
- The backup service's log shows `13:36:51` next to a request id stamped `21:36:51Z`: the same moment, two conventions.
- Formats with no zone: the Python logging most apps and services use, every web app's request lines, the program supervisor, and the terminal service. Formats that already carry UTC: the memory guard, and every structured event file (agents, routines, backups, window activity).
- Some lines have no time at all (setup messages, startup banners). They need a time too.

**The rule.** Every log line written in the workspace must carry either a UTC time or a time with its own zone offset (for example `2026-12-02T11:35:10-08:00`). The viewer then only converts for display, which is presentation, not interpretation.

**Where the fix goes.** Almost all affected programs come with the template, so the fix belongs to the template's maintainers, not to one workspace:
- the shared logging setup most Python programs use (one change covers most of them),
- the program supervisor's log setting,
- the web apps' request-line format,
- the convention new apps are built with, so apps people build later follow it too.

Status: not yet reported upstream.

---

## Where the research report conflicts with the decisions

The report below was written before the ground rule. These parts of it need to change:

1. **Inferred severity** (`level_inferred`, deriving a level from a web status code). Conflicts with "never change severity". Replaced by the logging standard: every program writes a severity on every line.
2. **Converting local times to UTC in the indexer** (`ts_quality: converted`). Replaced by the UTC rule above: producers fix their output.
3. **Grouping repeated errors** (`fingerprint`, the `groups` endpoint). Grouping was rejected for the layout; a grouping endpoint should not be built unless that changes.
4. **Redaction at ingest** changes message text. Decided: drop it. Secrets are scrubbed by the program that writes the log (see the logging standard), with at most a withhold-the-line backstop.
5. **Showing only the first line of a message, with color codes stripped.** Probably fine as display, as long as the full original is one click away; confirm.

---

## Open questions

1. **Is the ordinary program log a compliance record**, or only the who-did-what record? It decides where the store lives and how long it is kept.
2. **Several people in one chat.** When several people queue messages into one chat, whose action is the agent's change? The report proposes the author of the turn's first message.
3. **LatchKey.** Ask Imbue's side for a record of credential use, or have the workspace wrap the client?
4. **Report the logging standard upstream now** (UTC, severity, no secrets), or keep it here and send it with the rest later?

---

## About the prototype

`system/apps/logs/` is a prototype. It does not read a live store: on first start it builds a frozen sample from the workspace's own records (program logs, agent transcripts, the project history, window activity, routine runs, memory-guard stops, backup events) into `data/.apps/logs/snapshot/`, and serves that. Three made-up teammates (labelled "made up") are added to show a shared workspace. Times without a zone are placed using the workspace's time zone setting, standing in for the UTC logging standard above. Not built yet: the collector, owner-only access in shared workspaces, live updates, and tests beyond the scaffold's.

---

## Appendix: full research report (as delivered 2026-12-02)

The background exploration's report, unedited. Also kept at `docs/system/specs/unified-logs-research.md`.

### Unified log and audit system: research report

Status: research only, nothing built. Grounded in a read-only survey of a live workspace on
2026-12-02 (13 agents, 30 supervised programs, about 13 days old).

#### Summary

The workspace already writes everything worth seeing, but into about 15 kinds of sink in
five on-disk families, with three timestamp conventions and no common notion of *who* did a
thing. Half the problem is already solved upstream of us: mngr, routines, backups, the OOM
guard and the shell all write `events.jsonl` streams with one shared envelope
(`timestamp`, `type`, `event_id`, `source`), and `mngr event` can already merge and follow
them. The other half -- supervisord's free-text stdout/stderr files -- is unstructured,
local-time, multi-line and mostly DEBUG. **Recommendation: a small stdlib-Python collector
shipped as one supervisord program (`log-indexer`), which tails the existing sinks without
changing them, normalizes into one entry shape, attributes each entry to an actor, and writes
a size-capped SQLite + FTS5 index outside the backed-up home tree; the viewer reads it only
through an HTTP query API whose filter language is the contract the natural-language agent
targets.** Because the scope is now enterprise audit ("who changed what" in shared
workspaces), tailing is necessary but not sufficient: today a file edit, a sharing change or a
credential use cannot be tied to the human who caused it. Closing that gap needs a thin,
explicit **audit-event layer** at about eight change points, written to its own hash-chained,
append-only stream that the index merely mirrors. The strongest counterargument is
"don't build a store at all, query the sources on read" (see section 2.4); it is the right MVP
for the developer viewer, and the wrong one for audit, which needs retention and integrity the
sources do not provide.

---

#### 1. Inventory of log sources

Paths are absolute on the surveyed machine. `$H` = `/home/user/.mngr` (mngr host dir),
`$W` = `/home/user/workspace`. "Backed up" = inside the home tree the restic `host-backup`
snapshots. Volumes are what was on disk at survey time.

##### 1.1 Supervised programs (free text)

| Source | Produced by | Lands in | Format | Rotation | Volume | Identity |
|---|---|---|---|---|---|---|
| 30 programs (apps + services) | supervisord, one `[program:x]` per `$W/system/supervisord.conf.d/<x>.conf` | `/var/log/supervisor/<x>-stdout.log`, `<x>-stderr.log` (container-local, **not** backed up) | Mixed, see below. Almost everything writes to **stderr**, including INFO/DEBUG; stdout files are mostly empty | `*_logfile_maxbytes=10MB`, `backups=3` on 28 of 30 programs (`changes-preview`, `changes-sample` set none, i.e. supervisord default 50MB x 10) | 8.4 MB total. `chat-stderr.log` 4.7 MB (about 3-4 MB on a busy day, 20k loguru lines + 12k HTTP lines on 2026-12-02); `system_interface-stderr.log` 1.8 MB, almost all HTTP access lines | Program name from file name only. No agent/chat id, though chat lines mention `agent-<32hex>` in text |
| supervisord itself | supervisord | `/var/log/supervisor/supervisord.log` | `2026-12-02 11:43:41,966 WARN stopped: ...` local time | 10MB x 3 | 50 KB | Program name in message (`spawned: 'changes-sample'`) |
| Xorg (Screen) | `screen-xorg` | `/var/log/supervisor/screen-xorg.Xorg.log` | Xorg's own `[ seconds]` relative stamps | none | 1.75 MB | none |
| Orphan supervisor temp logs | supervisord `AUTO` child logs | `oom-tag-backstop-stdout---supervisor-*.log`, `screen-watch-stdout---supervisor-*.log` (mode 0600) | text | none | < 1 KB | file name |
| Retired programs | `articles-lab`, `reading-lab`, `vm-exec-register` | still in `/var/log/supervisor/` with no conf | text | n/a | ~110 KB | file name |

Line formats seen inside the stderr files (all need a parser each):

- **loguru** (most Python apps/services): `2026-12-02 14:39:29.811 | DEBUG | module:function:53 - message`, local time with no offset. Has a level.
- **werkzeug access** (every Flask app): `127.0.0.1 - - [02/Dec/2026 14:39:33] "POST /api/... HTTP/1.1" 200 -`, local time, sometimes ANSI-coloured (`\x1b[35m`). No level; status code is the only severity hint.
- **earlyoom**: `2026-12-02T19:35:18.945Z ...` UTC.
- **libwebsockets** (`terminal-pty`): `[2026/12/02 11:35:25:9682] N: ...` with N/W/E levels.
- **bare prefixes**: `[share-gateway] TURN credential fetched ...`, `resource_sampler: ...`, `uv`'s `Checked 207 packages in 898ms`, Flask's `* Running on ...` banner: no time, no level.
- **Python tracebacks**: multi-line (one seen in `articles-stderr.log`).

Key consequence: **`stream=stderr` says nothing about severity** here.

##### 1.2 mngr and agents (structured JSONL, backed up)

| Source | Produced by | Lands in | Format | Rotation | Volume | Identity |
|---|---|---|---|---|---|---|
| mngr's own log | every `mngr` invocation | `$H/events/logs/mngr/events.jsonl` | Event envelope + `level`, `message`, `pid`, `command`, `module`, `function`, `line` | none seen | **43 MB / 64.7k lines**, overwhelmingly DEBUG | `pid`, `command`; agent only in message text |
| Agent discovery | `mngr observe` (`agent-observer` program) | `$H/events/mngr/discovery/events.jsonl` + `events.jsonl.<ts>` | envelope | renamed at about 50 MB | **47 MB + 52 MB** | full agent records |
| Agent snapshots / state changes | `mngr observe` | `$H/events/mngr/agents/events.jsonl` (37 MB), `$H/events/mngr/agent_states/events.jsonl` (3.4 MB) | envelope; `AGENT_STATE`, `AGENT_STATE_CHANGE` with `agent_id`, `agent_name`, `old_state`, `new_state` | not seen | 40 MB | `agent_id`, name, labels |
| Host activity | mngr | `$H/events/mngr/activity/events.jsonl` | bare envelope | none | 100 KB | none |
| Per-agent harness logs | mngr agent plugins | `$H/agents/<agent-id>/events/logs/{stream_transcript,common_transcript,claude_background_tasks}/events.jsonl` | envelope + level/message/pid | none | KB per agent | **agent id from path** |
| Agent transcripts (normalized) | mngr `common_transcript` converter | `$H/agents/<agent-id>/events/claude/common_transcript/events.jsonl` | `type` (`observation`, ...), `event_id`, `emitter`, tool calls and results | none | 60 KB for this short worker; agent dirs total 81 MB (largest 30 MB) | agent id from path; tool call ids |
| Agent transcripts (raw Claude) | Claude Code | `$H/agents/<agent-id>/logs/claude_transcript/events.jsonl` | Claude session JSONL (full prompts, tool inputs and outputs) | none | 560 KB for this worker | session id, agent id from path |
| Per-agent services/requests | mngr | `$H/agents/<agent-id>/events/{services,requests}/events.jsonl` | envelope | none | empty here | agent id |
| Agent identity | mngr | `$H/agents/<agent-id>/data.json` | JSON: `id`, `name`, `type`, `labels` (`lead_agent`, `user_created`/`agent_created`, `display_name`, `chat_id` when moved) | n/a | n/a | the join table for everything else |
| Destroyed agents | mngr | `$H/preserved/<name>--<agent-id>/...` | as above | until destroyed | none here | as above |
| Agent stderr | launch | `$H/agents/<agent-id>/stderr.log` | text | none | empty here | agent id |
| **Never index**: `$H/agents/<agent-id>/env`, `$H/env` | mngr | env files | secrets | | | |

##### 1.3 Chat app and background work (`data/`, backed up)

| Source | Lands in | Format | Identity |
|---|---|---|---|
| Message authorship | `$W/data/.apps/chat/chats/<chat-id>/authors.jsonl` | envelope; `message_id`, `author` (`user:<uuid>`), `display_name`, `text_sha256` | **the only per-message human attribution in the workspace**; chat id = dir name |
| Chat settings | `.../chats/<chat-id>/{naming,autocompact,fast_mode,suggestions}.json` | state files, overwritten, no history | chat id |
| Background commands | `$W/data/.tasks/run-in-background/<task-id>/{output.log,exit_code,runner.log}` (873 dirs here) and `$W/data/.apps/chat/background_tasks/<agent-id>/run_in_background-<id>.json` (0600) | interleaved text; small JSON (`description`, `command`, `started_at`, `pid`) | caller agent id from path |
| Worker reports | `$W/data/.tasks/launch-task/<name>/reports/` | markdown | `lead_agent` label |

##### 1.4 Routines, backups, memory guard, and other services

| Source | Produced by | Lands in | Format | Rotation | Identity |
|---|---|---|---|---|---|
| Routine tick | cron (`system/libs/routines/with_agent_env.sh ... routines tick >> ...`) | `/var/log/supervisor/routines-tick.log` | loguru without timestamp prefix + bare lines (`started articles-morning-fetch`) | **none** (not a supervisord log) | routine id in text |
| Routine run ledger | `routines run` | `$W/data/.state/routines/events/runs/events.jsonl` | envelope; `run_started`/`run_finished`, `routine_id`, `run_id`, `outcome`, `exit_code`, `duration_seconds`, `chat_id`, `output_tail` | archived past 16 MB | routine id, run id, chat id |
| Routine run output | runner | `$W/data/.state/routines/<id>/runs/<run-id>/log` | raw command output | pruned at 90 days | from path |
| Backups | `host-backup` | `$H/agents/<primary-agent>/events/backup/events.jsonl` (located via `$H/host_backup/service_events_dir`) | envelope (spaced JSON); `tick_id`, `restic_*`, `backup_slow`, captured stdout/stderr capped 16 KB | renamed at 8 MiB, 2 kept | tick id; note it lives under the *primary agent's* dir |
| Backup debug | `host-backup` loguru | `host-backup-stderr.log`, plus a stray `/tmp/host-backup.log` | text | supervisord / none | none |
| OOM shed ledger | earlyoom hook | `$W/data/.state/oom_priority/events/shed.jsonl` | flat JSON (`timestamp`, `type: process_shed`, `pid`, `comm`, `agent_name`, `is_worker`, `badness_kib`) -- **no `event_id`** | none | `agent_name` when known |
| Resource samples | `resource_sampler` | `$W/data/.state/system-monitor/history.jsonl` | `{"t": epoch_ms, "cpu", "memory"}` metrics | n/a | none -- **metrics, not logs; belongs to System Monitor** |
| Shell activity | `system_interface` | `$W/data/.state/system_interface/events/client_activity/events.jsonl` (265 KB) | envelope; `client_id`, `desktop_id`, `app`, `window_id`, `kind` | `event_streams` archive rule | client id (not a user id) |
| Share gateway access | Caddy in `share-gateway` | `$W/data/.state/share_gateway/access.log` (0600) | Caddy JSON: `ts` epoch, `request.remote_ip`, `client_ip`, `host`, `uri`, `status`, **`user_id`** (empty on all 8 lines seen) | none seen | remote IP, user id when authenticated |
| Update dispatcher | update-apply | `$W/data/.state/update-apply/dispatcher.log` | `2026-12-02T18:37:25Z message` | none | agent names in text |
| Isolated previews | `serve_isolated_instance.py` | `$W/data/.state/isolated-instances/<name>/wrapper.log` | `===== boot ... =====` | none | instance name |
| Caretaker | weekly routine `caretaker_check.sh` | its routine run log (`log()` prints `<UTC> caretaker_check: ...`) | text | routine rule | routine |
| env-converge / bootstrap | `env-converge` program | `env-converge-stderr.log` | loguru + uv | supervisord | none |
| Ad-hoc command logs | agents | `/tmp/*.log`, `/var/tmp/*.log` (e.g. `cb-npm.log`, `changes-8093.log`) | anything | none | none -- out of scope, but proof that agents create sinks nobody will find |
| GitHub push hook | `github_sync` post-commit hook | `/tmp/post-commit-push.log` | text | none | absent here (sync not enabled) |
| Git history | every agent commit | `$W/.git` | author = `<Agent-Name> <agent-<id>@host-<id>>` for workspace commits | n/a | **agent** id, never the human who asked |

##### 1.5 LatchKey (connected accounts)

LatchKey inside the workspace is **only a client**: `npm install -g latchkey@${LATCHKEY_VERSION}`
(`$W/system/scripts/setup_system.sh`, pinned 3.22.1), the CLI at
`/usr/local/lib/node_modules/latchkey/`. The environment carries `LATCHKEY_GATEWAY`
(`http://host.docker.internal`), `LATCHKEY_GATEWAY_PASSWORD` and `LATCHKEY_DISABLE_COUNTING=1`.
There is no `~/.latchkey` directory and no log file in the container; the gateway that holds
credentials and records grants runs **outside**, in Imbue Studio on the user's machine. Inside,
credential use is visible only as `latchkey curl ...` commands in agent transcripts and the
permission-request hook (`$W/system/scripts/agent_latchkey_request_standalone.sh`). An
audit trail of credential use therefore needs the gateway to export events, or the client to
emit one per call (section 7).

##### 1.6 Not a source

- **journald**: `journalctl` exists, but PID 1 is `sh`; no systemd, no journald.
- **System Monitor** (`system/apps/system_monitor/`) owns CPU/memory/disk metrics and already
  renders the shed ledger. Boundary: logs and audit events here; numeric time series stay
  there. The log viewer may *link* a shed event to the monitor's memory view, not chart it.

##### 1.7 Cross-cutting findings

1. **Three time conventions.** Event files are UTC `Z`. loguru, werkzeug and supervisord write
   *local* time without an offset (container TZ is `America/Los_Angeles`, set from
   `data/.state/user_timezone` at boot -- `/etc/localtime` mtime equals boot time). If the user
   changes timezone, older naive lines become ambiguous; DST fall-back makes an hour ambiguous
   every year. `host-backup-stderr.log` shows `13:36:51` beside a request id `21:36:51Z`.
2. **The envelope is almost shared.** `shed.jsonl` lacks `event_id`; `history.jsonl` and Caddy
   use epoch numbers; host-backup writes spaced JSON. All trivially normalizable.
3. **Volume is dominated by DEBUG noise** in two places: mngr's own log and discovery
   (~140 MB in 13 days). Indexing everything verbatim would dwarf the useful records.
4. **The restic backup already carries ~250 MB of churning JSONL** under `$H/events`. Not our
   problem to fix, but a reason not to add a second large churning file to the home tree.

---

#### 2. Recommended architecture

##### 2.1 Shape

```
producers (unchanged) ──► log-indexer (one supervisord program, stdlib Python)
  /var/log/supervisor/*.log        ├─ source registry (globs + parser per family)
  $H/**/events.jsonl                ├─ tailers: stat-poll every 1 s, (inode, offset) checkpoints
  data/.state/**/events.jsonl       ├─ normalize -> entry shape, attribute actor
  data/.state/routines/*/runs/*/log ├─ redact
  audit stream (new, section 7) ────┤
                                    └─ SQLite (WAL) + FTS5, size-capped
                                         /var/lib/workspace-logs/index.db
viewer app ──HTTP──► query API (in the indexer process, or a thin Flask app over the same file)
NL query box ──► agent emits filter JSON ──► same API (returns filter + count)
```

- **Source registry is data, not code.** Supervisord sources are discovered by parsing
  `stdout_logfile`/`stderr_logfile` out of `system/supervisord.conf.d/*.conf`, so a user-built
  app is picked up with no change; event sources by globbing `events/**/events.jsonl` under
  `$H` and `data/.state`. Each glob maps to a parser (`loguru`, `werkzeug`, `supervisord`,
  `lws`, `envelope_jsonl`, `caddy_json`, `plain`). Unknown lines become `level=null`
  entries, never dropped.
- **Tailing** by polling `stat()` (not inotify, whose coverage under gVisor is not something to
  bet on). A checkpoint per file is `(dev, inode, offset, first-64-bytes hash)` stored in the
  same SQLite transaction as the entries it produced, so a shed or restart resumes exactly,
  with no duplicates. Supervisord renames on rotation (`x.log` -> `x.log.1`); the tailer
  finishes the old inode before moving on. mngr/backup/event_streams rotations also rename.
- **Multi-line**: lines that do not start with a recognized prefix (tracebacks) fold into the
  previous entry until the next prefixed line or 500 ms of silence.
- **Store location**: `/var/lib/workspace-logs/` (container disk, outside the restic tree,
  like `/var/log/supervisor`). The index is derived and rebuildable from the sources *except*
  for supervisord lines that have rotated away; that loss is acceptable for the operational
  log. The **audit stream is the opposite** -- it is the record of truth and lives in
  `data/.state/audit/` so restic keeps it (one small append-only file per day: low file count,
  no churn). Never `/tmp` (RAM disk).
- **Indexing policy**: index all entries at INFO and above; DEBUG from mngr's own log and
  discovery is indexed with a 24 h TTL (or summarized as counts), so the store reflects what a
  human wants and not 140 MB of discovery snapshots. Transcripts: index **metadata only** --
  turn start/end, tool call name + target, errors, and the `authors.jsonl` record -- never
  message bodies or tool outputs; the entry's `origin` links to the transcript, which the chat
  app already renders natively.

##### 2.2 Options compared

| | Custom Python collector | Fluent Bit | Vector | OpenTelemetry Collector | journald-style |
|---|---|---|---|---|---|
| Tail + rotation + checkpoints | write ourselves (~300 lines) | excellent, built-in SQLite offset DB | excellent | good (filelog receiver) | n/a: producers must write to it |
| Parse our 7 formats + envelope | yes, one file per format | regex/Lua parsers; multiline OK | VRL, very capable | operators, verbose | n/a |
| **Queryable local store** | SQLite FTS5 (stdlib, verified 3.46.1 with FTS5 here) | **none**; outputs to files/HTTP/etc. | **none** | **none** | journal files + `journalctl` |
| Query API for the viewer | ours | still ours | still ours | still ours | `journalctl -o json` only, no FTS, no grouping |
| Actor attribution (joins with `data.json`, `authors.jsonl`) | natural | Lua script | VRL enrichment tables, awkward for live joins | processors, awkward | no |
| RSS | ~25-40 MB | ~10-20 MB | ~50-150 MB | ~100 MB+ | journald ~10 MB, but needs systemd (PID 1 is `sh`) |
| Ship in template | pure Python in the root venv, nothing to install | ~30 MB binary, pinned + checksummed in `setup_system.sh` | ~120 MB binary | ~200 MB binary | change PID 1: no |
| gVisor | plain file I/O | fine with stat polling | fine | fine | no systemd |
| Tested/hardened like other workspace code | yes, same pytest + ratchets | config only | config only | config only | n/a |

Every off-the-shelf agent solves only the *ingest* half; the store, the query API, the
audit-actor joins and the redaction policy are ours in every option. Adding a second runtime
(Fluent Bit) to save ~300 lines of tailer is not worth a new pinned binary, a second config
language, and a second process for earlyoom to rank. journald is out (no systemd under the
container's `sh` PID 1, and every producer would have to change).

##### 2.3 Fit to the constraints

- **Memory / earlyoom**: one Python process, bounded batch sizes, SQLite page cache capped
  (`PRAGMA cache_size=-8000`, 8 MB). Tag it with `oom_tag_service.py` in a band *below* user
  apps: losing it costs only lag, since checkpoints make it catch up.
- **Restic (file-count sensitive)**: the index is outside the backup; the audit stream adds one
  file per day. Nothing creates per-entry files.
- **gVisor**: no inotify dependency, no ptrace, no eBPF; metadata-heavy globbing is done once
  per minute, not per poll.
- **Template**: one `system/supervisord.conf.d/log-indexer.conf`, one lib under
  `system/libs/`, one app under `system/apps/`. Source registry defaults ship in the template;
  a workspace can add globs.

##### 2.4 The strongest counterargument

**"Don't build a store; read on demand."** `mngr event` already merges and follows every
`events.jsonl` under a host with CEL filters, and the remaining supervisord files are small.
A viewer that shells out to it plus a file tailer has zero storage cost, zero duplication,
nothing to keep consistent, and nothing new to back up. For a developer debugging today's
problem, this is genuinely better, and it is the right fallback if the indexer is down.

It loses on the new requirements: (1) **completeness and auditability** -- a count across
"everything app X did last month" needs a store that still has last month after supervisord
has rotated it; (2) **integrity** -- source files are mutable and unchained; (3) **speed** --
full-text search and histograms over ~250 MB of JSONL by scanning, under gVisor's slow file
metadata, are seconds-to-minutes per query; (4) **actor joins** need the identity tables in
one place. Runner-up counterargument: Fluent Bit's tailer is battle-tested where ours is new;
mitigated by keeping ours deliberately small and covering rotation with tests.

---

#### 3. Entry shape: validation against the sources

| Field | Who can fill it | Gap |
|---|---|---|
| `id` | events: `event_id` (missing in `shed.jsonl`); text: none | derive: `sha1(file identity, offset)`; prefer `event_id` |
| `ts` | events (UTC), earlyoom (UTC), loguru/werkzeug/supervisord (**naive local**), lws (local), Caddy (epoch) | banners, `uv` lines, tick log lines carry no time at all -> inherit previous line or ingest time; must be flagged |
| `source` | file name / event `source` | fine |
| `source_kind` | app vs service needs `app.toml` presence; agent from `$H/agents/`; routine from ledger | `mngr` internals, share gateway, Xorg fit nowhere -> `system` |
| `stream` | supervisord file name | plain files (Xorg log, run logs, dispatcher log) are neither stdout nor stderr |
| `level` | loguru, supervisord, lws, mngr events | werkzeug (status code), Caddy, bare prefixes, `uv`: none -> must be inferred or null; **stderr is not error** |
| `message` | all | tracebacks are multi-line; ANSI codes must be stripped |
| `fields` | events: everything beyond the envelope | text sources: loguru `module:function:line`, werkzeug method/path/status |
| `agent_id` | per-agent paths, `agent_states`, shed `agent_name` (name, not id), git author | service logs: only text mentions |
| `chat_id` | chat dirs, routine `chat_id`, `labels.chat_id` | chat id equals agent id until a chat moves agents; do not assume |
| `raw` | all | transcripts must **not** be copied; tracebacks span lines; Caddy lines carry IPs |
| `origin` | all files | rotation moves the path; offsets in `.gz` archives are not seekable |

#### 4. Entry shape: corrections for the UI

```jsonc
{
  "id": "str",                     // event_id when the source has one, else sha1(file_id, offset)
  "seq": 123456,                   // NEW: monotonic store sequence; the stable sort + cursor key
  "ts": "2026-12-02T22:39:29.811Z",// always UTC, millisecond precision
  "ts_quality": "exact|converted|inherited|ingested", // NEW: local->UTC conversion or no stamp at all
  "ingested_at": "ISO-8601 UTC",   // NEW
  "source": "chat",
  "source_kind": "app|service|agent|routine|system|audit",   // + "audit" for the new stream
  "stream": "stdout|stderr|event|file",                        // + "file" for plain log files
  "level": "debug|info|warn|error|fatal|null",                 // null when unknown, never guessed silently
  "level_inferred": false,         // NEW: true when derived from e.g. an HTTP 5xx
  "event_type": "run_finished|null",// NEW: the event's `type`; drives action-type filters
  "message": "str",                // first line, ANSI-stripped
  "line_count": 1,                 // NEW: >1 for folded tracebacks
  "fields": {},
  "actor": {                       // NEW (section 7)
    "kind": "owner|collaborator|visiting_agent|chat_agent|worker_agent|routine|system|unknown",
    "id": "user:<uuid>|agent-<id>|routine:<id>|program:<name>",
    "display_name": "str|null",
    "on_behalf_of": {"kind": "...", "id": "...", "display_name": "..."} // e.g. worker -> chat -> human
  },
  "action": "file.write|app.install|share.grant|credential.use|tool.call|...|null", // NEW
  "target": {"type": "file|app|setting|share|credential|agent|routine", "id": "str", "label": "str"} , // NEW, nullable
  "agent_id": "str|null", "chat_id": "str|null",
  "routine_id": "str|null", "run_id": "str|null",   // NEW: first-class, the timeline groups on them
  "fingerprint": "str|null",       // NEW: hash of message with numbers/ids/paths masked; groups repeats
  "raw": "str",                    // capped at 64 KB
  "raw_truncated": false,          // NEW
  "redacted": false,               // NEW: true when the redactor changed message/raw
  "visibility": "owner|members",   // NEW (section 6)
  "origin": {
    "path": "str", "offset": 0, "line": 0,
    "file_id": "dev:inode",        // NEW: survives rename on rotation
    "available": true              // NEW: false once the source rotated away; raw is then the only copy
  },
  "chain": {"prev": "hex", "hash": "hex"}  // NEW, audit entries only (section 8)
}
```

Changes in one line each: UTC everywhere with a quality flag; nullable level with an
inference flag; `file` stream and `audit` kind; promote `event_type`, `routine_id`, `run_id`
to columns; add `actor` / `action` / `target` for the audit timeline; add `seq` and
`fingerprint`; make truncation, redaction and source availability explicit.

---

#### 5. Query API sketch

All reads go through one filter object, so the viewer, the NL box and exports execute the
same thing.

##### 5.1 Filter language (what the NL agent targets)

```jsonc
{
  "time":    {"from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z"}, // half-open, UTC; required
  "sources": ["articles"],            // exact names; "articles*" glob allowed
  "source_kinds": ["app"],
  "actors":  [{"kind": "collaborator", "id": "user:3f9a..."}],    // or {"display_name": "Alex"}
  "actions": ["file.*", "share.grant"],
  "targets": [{"type": "app", "id": "articles"}],
  "levels":  {"min": "warn"},          // or {"in": ["error","fatal"]}
  "agent_ids": [], "chat_ids": [], "routine_ids": [], "run_ids": [],
  "event_types": ["run_finished"],
  "text":    {"match": "TimeoutError", "mode": "phrase|fts|regex"}, // regex only within the other filters
  "include_debug": false,
  "visibility_scope": "caller"        // server-enforced, never client-supplied in effect
}
```

Rules that make completeness auditable: the server **normalizes** the filter (expands globs to
the concrete source list, resolves display names to ids, fills defaults) and echoes that
normalized form; unknown keys are an error, not ignored; a time range is mandatory so "all"
is never implicit. The agent only writes the filter -- it never sees or ranks results.

##### 5.2 Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /api/logs/query` `{filter, cursor?, limit<=500, order}` | -> `{filter_applied, total_count, count_exact: true, entries, next_cursor, index_lag_seconds, sources_lagging:[...]}`. Keyset pagination on `(ts, seq)` so pages never skip or repeat. |
| `POST /api/logs/count` `{filter}` | exact count only (cheap confirmation for the NL box). |
| `GET /api/logs/stream?filter=<b64>` | live tail as Server-Sent Events, resumable with `Last-Event-ID = seq`. |
| `GET /api/logs/entry/<id>?context=20` | one entry plus N neighbours from the same origin. |
| `GET /api/logs/entry/<id>/raw` | the original record rendered natively (JSON pretty-printed, transcript link to chat), with path + offset. |
| `POST /api/logs/histogram` `{filter, bucket:"5m", group_by:"level|source|actor"}` | timeline bars. |
| `POST /api/logs/groups` `{filter}` | repeated errors grouped by `fingerprint`: count, first/last seen, sample id. |
| `GET /api/logs/sources` | registry with per-source status: last entry, lag, bytes, entries by level over 24 h, parse-failure count, `available`. |
| `POST /api/nl/translate` `{question}` | the agent's output: `{filter, explanation}` only; the UI shows the filter as editable chips, then calls `query`. |
| `POST /api/audit/export` `{filter, format:"jsonl|csv"}` | section 8. |
| `GET /api/audit/verify?from=&to=` | recomputes the hash chain, returns first broken link if any. |

---

#### 6. Retention, privacy and safety

**Retention** (defaults, configurable per workspace in a settings file):

| Class | Store | Default |
|---|---|---|
| DEBUG operational | index | 24 h |
| INFO+ operational | index | 30 days, total index cap 256 MB, oldest evicted first, per-source cap so one noisy program cannot evict the rest |
| Audit events | `data/.state/audit/` (backed up) + mirrored in index | 1 year by default, never evicted by size pressure; deletion only by an explicit retention job that itself writes an audit event |
| Sources themselves | unchanged | their own rotation |

**Privacy and secrets**

- **Excluded entirely**: `$H/**/env`, `data/.secrets/`, `$H/agents/*/logs/claude_transcript/`
  (raw Claude JSONL: full prompts, tool inputs and outputs, potentially pasted secrets), message
  bodies and tool outputs in `common_transcript`.
- **Metadata only**: transcripts (tool name, target path/URL host, outcome), `authors.jsonl`
  (author, display name, message id -- not text; the file already stores only a hash).
- **Redacted at ingest**: a regex pass for bearer tokens, `password=`, `Authorization:`
  headers, AWS/GitHub/Slack token shapes, URL query secrets; the workspace already pins
  `betterleaks` and `kingfisher` (`system/scripts/install_secret_scanners.sh`), whose rule sets
  can seed the patterns. `redacted=true` marks the entry; the raw record stays reachable only
  through its origin file, under the origin file's own permissions.
- **Personal data**: share-gateway access lines carry visitor IPs and `user_id`; presence
  `owner.json` carries the owner's email. IPs are indexed truncated (/24) unless the owner
  opts in for audit.
- **LatchKey**: no credential *values* ever pass through the container's logs by design (the
  gateway injects them); log *which service* and *which agent*, never headers or bodies.

**Who sees what in a shared workspace**: the viewer and API are **owner-only by default**
(audit data about collaborators is the owner's to see). An enterprise setting can grant
`members` a scoped view (their own actions + operational logs). Visiting agents get no log
access. Every query of the audit API is itself an audit event (`audit.read`). Enforcement is
server-side on `visibility` and the caller identity the share gateway supplies; the client
cannot widen it.

---

#### 7. Audit trail: who changed what

##### 7.1 Attribution today, per source

| Source | Owner | Named collaborator | Visiting agent | Chat agent | Routine | System |
|---|---|---|---|---|---|---|
| Chat messages (`authors.jsonl`) | yes (`user:<uuid>`, display name) | **yes** -- the `[from: <name>]` prefix is backed by this record | as author when it messages a chat | n/a | routine chats via `chat_id` | n/a |
| Agent transcripts | indirectly (via the message that started the turn) | indirectly | its own transcript, if on this host | **yes**, every tool call | via routine chat | n/a |
| Git commits | no -- author is the agent | no | if it commits here | **yes** (`Agent-Name <agent-<id>@host-<id>>`) | if the routine's agent commits | `minds-bootstrap`, `update-self` |
| Agent lifecycle (`agent_states`, `data.json`) | `labels.user_created` | no | no | yes | `routine` chat label | yes |
| Worker agents | via `labels.lead_agent` -> lead chat -> message author | same chain | no | yes | n/a | n/a |
| Routine ledger | if `trigger=manual`, not who | no | no | `chat_id` | **yes** | scheduled |
| Share-gateway access log | IP + `user_id` (empty on every line seen) | same | no | no | no | no |
| Shell activity (`client_activity`) | `client_id` -> `presence/users/*.json` mapping not recorded per event | same | no | no | no | no |
| Files under `data/` (gitignored), settings JSON, sharing state, app registrations | **none** | **none** | **none** | only if found in a transcript | **none** | **none** |
| LatchKey credential use | **not in the container** (gateway is on the user's machine) | | | `latchkey curl` visible in transcript | | |
| Supervisord / service logs | no | no | no | text mentions only | no | yes (program) |

##### 7.2 What is missing

1. **Human -> agent -> change chain.** The pieces exist (message author -> chat -> agent ->
   tool call -> commit) but nothing links them by id: a commit does not carry the message id
   that requested it, and a tool call does not carry the human author of its turn.
2. **Everything outside git** has no actor and no history: `data/` edits (user documents,
   app data), state files overwritten in place (`naming.json`, `share_gateway/status.json`),
   app installs (`data/.state/apps.toml`), routine definitions.
3. **Sharing and permission changes** leave only current state, not a change record.
4. **Credential use** is recorded outside the workspace only.
5. **Visiting agents** arrive as message authors but have no stable identity class.
6. **No integrity**: every source is a mutable file the same root user can rewrite.

##### 7.3 Minimal audit-event layer

One tiny stdlib helper, `audit.emit(action, target, actor=None, details={})`, that appends to
`data/.state/audit/events-<YYYY-MM-DD>.jsonl` using the existing envelope plus `actor`,
`action`, `target`, `chain`. Actor resolution is automatic: inside an agent it reads
`MNGR_AGENT_ID` and the current turn's author (the chat app writes the active
`message_id -> author` to the agent's state dir when it delivers a message; a worker inherits
`on_behalf_of` from `labels.lead_agent`); inside a request handler, from the share gateway's
authenticated user header; otherwise `system:<program>`.

Emit points (about eight, each a few lines):

| Change point | Where | Action |
|---|---|---|
| Agent tool calls that write | Claude Code `PostToolUse` hook (hooks already exist in `system/scripts/`) | `tool.call` with tool name + target path / command head; `file.write` for Edit/Write |
| Commits | existing `post-commit` hook | `git.commit` with sha, plus the turn's `message_id` and author in a commit trailer |
| User file edits in Files app / app data writes | Files app save handler | `file.write` |
| App install / change / remove | `forward_port.py` registration, `supervisorctl update` wrapper in `update-app` | `app.install|app.update|app.remove` |
| Settings | shell settings endpoints, routine create/edit/delete (`routines` CLI) | `setting.change`, `routine.change` |
| Sharing / permissions | share-gateway enable/disable, member invites, permission grants | `share.grant|share.revoke` |
| Credential use | latchkey client wrapper (or gateway export, upstream) | `credential.use` with service + agent, never values |
| Agent lifecycle | `mngr` create/destroy via the chat app | `agent.create|agent.destroy` |

Plus a **file-integrity sweep** for writes that bypass all of the above (a shell `>`): the
indexer compares `data/` mtimes each minute and emits `file.write` with
`actor.kind=unknown`, so the gap is visible rather than silent.

---

#### 8. Tamper-evidence, retention and export

- **Append-only**: the audit files are opened `O_APPEND` by the helper only; the indexer never
  writes them. Daily files keep each file small and restic-friendly.
- **Hash chain**: each entry's `chain.hash = sha256(prev_hash || canonical_json(entry without
  chain))`; the first entry of a day chains from the previous day's last hash. `GET
  /api/audit/verify` recomputes and reports the first broken link.
- **Anchoring** (the honest limit): a root user inside the container can rewrite the whole
  chain consistently. Real tamper-evidence needs the daily head hash to leave the container:
  publish it to Imbue Studio / the backup repository (restic snapshots already are an
  off-box, time-stamped copy), or to the enterprise SIEM via export. Without an external
  anchor, the chain detects accidental or partial edits, not a determined insider.
- **Retention**: 1 year default for audit, configurable per policy; expiry is a logged action;
  legal hold flag suspends expiry.
- **Export**: `POST /api/audit/export` streams JSONL (or CSV) for any filter, with a manifest
  (`filter_applied`, count, first/last hash, export sha256). Later: a push to syslog/OTLP so an
  enterprise can feed many workspaces into its own SIEM -- the place where a "many shared
  workspaces" view really belongs; each workspace's indexer stays local and the fleet view
  aggregates exports.

---

#### 9. Effort estimate

| Phase | Scope | Estimate |
|---|---|---|
| **MVP: operational timeline** | registry from `supervisord.conf.d` + event globs; parsers for loguru, werkzeug, supervisord, envelope JSONL; checkpointed tailer; SQLite + FTS5; `query`/`count`/`sources`/`entry` API with the filter language; retention cap; redaction pass; supervisord program; tests for rotation, restart, local-time conversion | 4-6 days |
| **MVP+: audit spine** | `audit.emit` helper; PostToolUse + post-commit + routines + app-registration emit points; actor resolution (message author -> agent -> worker chain); hash chain + verify; owner-only enforcement | 4-5 days |
| **Phase 2** | SSE live tail, histogram, fingerprint groups, NL translate endpoint with filter echo, export, remaining parsers (lws, Caddy, Xorg), transcript metadata extraction | 4-6 days |
| **Phase 3 (needs others)** | LatchKey gateway event export (Imbue Studio), share-gateway authenticated user ids, external hash anchoring, fleet export to SIEM, producer fixes (loguru format with UTC offset, levels on bare prints) | depends on owners |

#### 10. Risks and open questions

- **Actor resolution in agents depends on the chat app writing the current turn's author**;
  multiple people messaging one chat concurrently (queued messages) makes "who caused this
  tool call" ambiguous. Needs a rule (author of the turn's first message) and UI honesty.
- **Upstream ownership**: mngr's event volume, LatchKey's gateway logs, the chat app's author
  record and git trailers are built-in code; changes go upstream, not local patches.
- **Local-time parsing** is lossy around DST and after a timezone change; the real fix is a
  producer-side log format with offsets.
- **Root inside the container** limits what tamper-evidence can promise (section 8).
- **gVisor stat-polling cost** across ~40 files at 1 s: should be negligible, to be measured.
- **Is the operational log a compliance record?** If yes, its 30-day/size-capped retention and
  its rebuildable-from-sources location are wrong for it. Recommendation: no -- only the audit
  stream is the compliance record.
- **Members' visibility** in shared workspaces is a product/legal decision, not a technical one.
- **The fleet view** (many workspaces) is out of scope for an in-workspace app; confirm the
  enterprise story expects export to their SIEM rather than a cross-workspace Imbue console.
