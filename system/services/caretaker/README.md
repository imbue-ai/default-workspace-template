# caretaker

The **Caretaker** keeps a workspace healthy overnight: it repairs what broke
and runs the harden passes that never ran. This package is its deterministic
half, the nightly check, which decides whether the Caretaker's chat is woken at
all. The agent's half is the `caretaker` skill (`.agents/skills/caretaker/`).

Unlike the other packages in `system/services/`, the Caretaker is a routine
rather than a supervised program: it has no `[program:*]` block. The routine
`caretaker` (`system/routines/caretaker.toml`, "Nightly check-up") runs
`caretaker check` every night when quiet hours open, and its cadence, catch-up
after downtime and retry of failed runs come from the routines library
(`system/libs/routines/`).

## The check

`caretaker check` costs nothing on a night with nothing to do: no chat, no
usage, one line in the routine's run list. It reads:

- **What is wrong**, through five probes (`findings.py`). Three are problems
  acted on the night they are found: routines that are failing, overdue, broken
  or waiting on the user, or whose command runs keep succeeding while their logs
  report failures (never its own), services supervisord reports as
  `FATAL`, `BACKOFF` or `EXITED` when their state is not one they are expected
  to be in, and a disk with no more room left than the resource gauge's disk
  warning level (5 GB unless the user changed it in the gauge's settings, and
  never while they have it off), judged by `disk_headroom.warning_level` as
  the gauge judges it. It goes by the space left and not the share used, which
  on a disk the workspace shares with its machine (a docker container's) is
  mostly what else the machine holds; on a cloud machine the space left is the
  disk quota's, which can fill before the disk does. Two are gathered into
  a weekly note: hard errors in the service logs since the last note, and
  processes the memory guard stopped. The state keeps how far the last note's
  scan read each log, and the next scan starts there (a rotated or truncated
  log is read from its start), so an error is told once even when its line
  carries no date. The services, their logs and the routines that succeed
  while logging failures are read through `app_error_scan`, the same survey
  the `check-app-errors` skill reports.
- **What is owed**, from `app-manifest harden-status`: the creations with no
  marker or with changes since their marker (`system/libs/app_manifest`,
  "Hardening markers").
- **What was left alone** (`tickets.py`): open `tk` tickets nobody has changed
  for a day (steps aside), each typed as an editing lease, a pass ticket (with
  the worker it names) or anything else, and report files left in flows'
  scratch folders under `data/.tasks` (the harden passes' own reports and the
  background-task logs aside). Each ticket's holder and worker is looked up in
  the chat app's agent listing (`oom_priority.owners`), or, when the chat app
  cannot answer, in `mngr list` and the background-task markers
  (`caretaker/agents.py`), as busy, idle, archived or gone; when neither can
  be read, or mngr fails on some agents and leaves that one out, as unknown,
  which the Caretaker treats as busy. A chat app that is up but cannot list
  the agents is itself a finding, `AGENT_LISTING`, unless its program is
  already a service finding.
- **Quiet hours** (`quiet_hours.py`): the hours an automatic update may start
  in, from the workspace's update settings: its own hours when it has them,
  else the account's, else 02:00 to 05:00, read in the timezone the workspace
  records, and whether the workspace's automatic updates are on.

Before any of that, the check waits for **the night's update**
(`updates.py`). The update's window opens with quiet hours, and the Caretaker
never works beside it. The check reads the update as the shell's update routes
do (`workspace_update_control.state.read_update_state`) and waits, reading it
again each minute, while one runs or is about to start: an armed update whose
window is open and that the dispatcher has not tried yet, or one the workspace
is about to arm for itself. It stops waiting on an update that has not started
fifteen minutes on, or that is still running after six hours, and reports
either. A night it waited moves the end of quiet hours later by as long as it
waited (`harden_until` in the state and the briefing), so the update does not
cost that night's passes. The update pauses routines around its apply, which
stops a check waiting on it; the check that takes over goes on with that wait
(`update_wait` in the state, kept under the check's run id), so the time the
update took still counts from when the night's wait began. While an update
runs or waits on the user, no pass is started or resumed. What went wrong with
an update is a problem like any other, of kind `UPDATE`: a window held back or
closed without a start, a start that made no chat, a run that stalled, ended
without updating or waits on the user, and, in a workspace that updates itself,
a missing dispatcher cron line or a release channel not read for a day.

`check.py` decides from those and the stored state:

| The user's answer | The chat is woken when |
|---|---|
| never asked | at the second check, for the introduction: what the Caretaker is, what the check found, the consent question, the quiet hours |
| unanswered | a problem the user has not been told of is found, or a week has passed since they were last asked |
| no | never. A no turns the routine off; a check that runs with the routine switched back on reads that as a yes |
| yes | a new or changed problem is found; a pass was left in flight; inside quiet hours, a pass may start; the weekly note is due; a stale ticket or leftover report file has not been shown as it now stands (a lease or pass ticket, not within a week) |

The check's very first run only starts the clock. A routine that never ran is
due at once, which is the minute a workspace is created or an update brings
the routine, so the introduction waits for the nightly check after it. A pool
host boots while it is baked, before it has an owner, so its routine has run
by the time it is handed over and is overdue then. The boot that finds the
creator's initial data therefore runs `caretaker handed-over`, which, once per
workspace and only before the introduction, starts the clock again: the run the
routine catches up on at handover is a first run, and the introduction waits
for the nightly check after it as in any other workspace.

A wake that never reaches the chat (no provider is signed in, the chat app is
down) puts the state back as it was, so the next check decides the same again.

Once in each workspace, whatever the user's answer, the check writes the
markers of harden passes that ran before markers existed
(`app_manifest.hardening.backfill_markers`), so those creations are not
hardened again from scratch.

A problem wakes the chat once. It wakes it again when its fingerprint changes
(a failing routine that is now broken, a low disk that is now critical, though
not a critical one that eased back to low), or when it went away and came
back, unless the user dismissed it and it came back no worse. A pass that
failed is not started again until one of its creations changes.

When the chat is to be woken, the check writes
`data/.state/caretaker/briefing.json` (the reasons, the problems, the passes)
and wakes the chat as `routines wake caretaker` does, waiting for its turn, so
the chat's turn is the run. On a night it only asks (the introduction, or the
question again), it then shows the chat window and posts a notification filed
under the chat (`announce.py`), so the agent's turn is its one message and
nothing else. It also
keeps the routine's time of day at the start of quiet hours. The time is kept
in the routine's state (the routines library's `keep_schedule_in_state`), so
`system/routines/caretaker.toml` and the workspace's history are left alone;
rescheduling the routine in the Routines app rewrites the file as for any
workspace routine, and the next check moves it back to quiet hours.

## The commands the Caretaker records its work through

The agent never edits the state file. It runs:

- `caretaker consent yes|no`: the user's answer. A no also turns the routine
  off.
- `caretaker quiet-hours show` and `caretaker quiet-hours set <start> <end>`:
  the hours in force, and giving this workspace hours of its own (its
  automatic updates follow them, when it has them on; its answer on updating
  itself is left as it is). `set` moves the routine to the new start and says
  whether updates start in the hours too.
- `caretaker finding <key> resolved|failed|dismissed`: what came of a problem.
  `dismissed` is one the user explained or said to leave: like a failed repair
  it wakes the chat again only once it gets worse, and a yes leaves it be; its
  record is also kept when the problem goes away, so its return no worse is
  not new. What the user said is kept as a note in the workspace's memory
  (`data/memories/`), which every run reads before it raises a problem, and
  not in the state.
- `caretaker in-turn <name>`: prints `IN_TURN` while that agent has a turn in
  flight, `NOT_IN_TURN` when it does not (a chat only waiting on its own
  worker is between turns), and `UNKNOWN` when neither the chat app nor mngr
  can list the agents, mngr fails on some agents and leaves that one out, or
  that agent's state could not be observed.
- `caretaker report add --title <title> --details <details> [--ticket <id>]... [--file <path>]...`,
  `caretaker report show`, `caretaker report sent`: the built-in issues
  gathered for one report to Imbue, which goes out only when the user asks;
  `sent` empties it and prints what went.
- `caretaker next-pass`: the harden pass to start now, or why none may: one at
  a time, oldest unhardened work first, only inside quiet hours (or before
  `harden_until`), never while the workspace's update runs or waits on the
  user.
- `caretaker start-update`: starts the workspace's update now, as Imbue
  Studio's update button does, to the version its armed schedule names, else
  its release channel's. It refuses in a workspace that neither updates itself
  nor has an update scheduled, and exits 0 once the update's chat is made.
- `caretaker pass <slug> started --creation <type>:<name>... --worker <name>`,
  `caretaker pass <slug> done`, `caretaker pass <slug> failed`: a pass the
  Caretaker leads. `failed` with the `--creation` values and `--worker` also
  records a pass it never started, which is how one another chat is leading
  is left alone until its creations change.

## State

Everything is under `data/.state/caretaker/`: `state.json` (the answer, when
the user was asked, the problems reported, the passes in flight or failed,
whether the markers of earlier passes were written, when the workspace was
handed over, the last weekly note and how far its log scan read, the stale
tickets and report files last shown, the pending report, and tonight's
`harden_until`), written in one step under a file lock, and `briefing.json`,
the brief of the latest wake.

## The old weekly check-up's switch

Before minds-v0.11.5 the routine was a beta weekly check that shipped off, and
an off a user chose then is kept in the routine's state, where it outranks the
definition's on-by-default. `caretaker reset-old-switch`, which the boot runs,
puts that off back to the default when the nightly Caretaker has never run in
the workspace (there is no `state.json`), so the introduction asks the user as
in any other workspace. An off chosen once the nightly Caretaker has run, a
no included, is kept. It acts once per workspace (`old_switch_reset_done` beside
the state), so an off chosen after it is never touched.
