---
name: manage-routines
description: "See, add, change, run, pause, or remove the routines of this workspace -- everything that runs on a schedule and then exits (a command, or a skill run in a chat of its own). Use when the user asks for anything periodic (\"every morning\", \"once a week\", \"every 15 minutes\", \"remind me at 3pm\"), asks what runs on its own, or wants a scheduled thing turned off, retimed, run now, or fixed, and whenever something being built needs a scheduled job (a sync, a health check) -- that is a routine, never a supervisord program or a cron line. Also covers the built-in weekly Caretaker, which is a routine like any other."
metadata:
  author: imbue
---

# Managing routines

A **routine** is something that runs on a schedule and then exits: a command
run from the repo root, or a skill run in a chat of its own (what the
workspace calls an automation). Each is one TOML file, tracked like an app or
a skill: under `system/routines/<id>.toml` (the root `routines/` folder points
there), or, for a routine that belongs to an app built or installed in this
workspace, inside that app at `system/apps/<package>/routines/<id>.toml` (see
"Routines that belong to an app" below). `routines show <id>` prints where a
routine's file is. The `routines` command is how one is created or changed;
the Routines app (`http://routines.<workspace-host>/`) is where the user sees
them. Nothing is registered anywhere else: no cron lines, no supervisord
programs, no extra template.

Workspace updates are not routines either: the workspace schedules them
itself, and the Imbue Studio app may too, through the `update-self-dispatch`
cron entry, which runs the update dispatcher and its watchdog. Never make a
routine that runs update-self or that dispatcher; it would start a second
update beside that one.

Services that run continuously are not routines; they stay under supervisord
(the `update-app` skill). An app that needs periodic work makes it a routine
with `--app <name>`, never a loop or a thread inside its service.

## Contents

- First: confirm the timezone
- Add a routine
- What a skill routine needs
- See, change, run, pause, remove
- Routines that belong to an app
- How it runs
- The Caretaker

## First: confirm the timezone

Schedules run in the container's local time: the workspace's timezone, which
the user can change in Imbue Studio under Workspace settings > Timezone.
Before writing a schedule, compare it with the computer's:

```bash
uv run --no-sync .agents/skills/manage-routines/python/manage_routines_skill/workspace_timezone.py show
```

It prints the workspace's zone, the zone on record and whether the user chose
it, the computer's zone, and a verdict: same, differ, or one of the two zones
unknown. Routines run in the workspace's zone whatever the verdict.

The workspace's timezone is the user's setting, so never change it on your own,
even when it differs from the computer's. Write the schedule in the workspace's
zone. If the two differ and the schedule's times depend on it, tell the user
which zone the routine will run in, and that they can change the workspace's
zone in Workspace settings > Timezone.

Only when the user asks you to set the workspace's timezone, run:

```bash
uv run --no-sync .agents/skills/manage-routines/python/manage_routines_skill/workspace_timezone.py set <Area/City>
```

It asks Imbue Studio, which checks the zone and records it as the user's
choice, and applies the zone itself only when Studio cannot be reached or does
not apply it. The exit code says what comes next:

- `0`: set. Routines read the clock on every tick, so it applies to them at once.
- `1`: refused. Tell the user what it printed, and do not set the zone by hand.
- `2`: not a zone this workspace knows. Ask the user for an Area/City name, such as `America/Los_Angeles`.
- `3`: it needs the `minds-workspaces-update` permission on the workspace id it
  printed. Ask for it as the `imbue-studio` skill says, end your turn, and run
  `set` again once the user approves. If they deny it, tell them the zone was
  not changed, and do not ask again unless they do.
- `4`: applying it locally failed. Tell the user what it printed, which says
  what was and was not changed.

## Add a routine

A command, every day at 7:30 am:

```bash
uv run --no-sync routines add news-sync --title "News sync" --what "Pulls the morning headlines into a note." \
    --every 1d --at 07:30 -- uv run --no-sync python scripts/sync_news.py
```

A skill run in a chat of its own (an automation), on weekday mornings:

```bash
uv run --no-sync routines add inbox-digest --title "Morning inbox digest" --what "Reads new mail and writes a short summary note." \
    --every 1d --at 08:00 --days mon,tue,wed,thu,fri --skill inbox-digest
```

A one-off, once at a moment (local time):

```bash
uv run --no-sync routines add dentist-reminder --title "Dentist reminder" --what "Reminds you about Thursday's appointment." \
    --once 2026-11-05T09:00 --skill dentist-reminder
```

The schedule is `--every` (a number and `m`, `h`, `d`, `w` or `mo`; a minute
or longer) with an optional `--at HH:MM` (daily or slower), `--days` (weekdays,
comma separated) and `--day-of-month` (monthly), or `--once YYYY-MM-DDTHH:MM`.
Other flags: `--app <name>` (the app it belongs to), `--timeout` (how long a
run may take; `1h`), `--retry-after` (the gap before a failed run is retried;
`2m`), `--notify-after-failures` (failures in a row before the user is told;
`3`), `--disabled` (start switched off). The id is the file's name: lowercase
letters, digits and hyphens, and no two routines in the workspace share one,
wherever their files are.

`--app <name>` also decides where the file is written. For an app built or
installed in this workspace (it has a record
`system/config/apps/<name>.toml`, and the folder `system/apps/<package>/`
that record names), the definition goes into the app's own
folder, `system/apps/<package>/routines/<id>.toml`, so the routine is part of
the app and goes wherever the app goes. For a built-in app, or a name that is
no app, the file goes under `system/routines/` and the name only groups the
routine in the list. The command prints the path it wrote.

The title and the sentence are the user's words for it, not the command's:
"Morning inbox digest" and "Reads new mail and writes a short summary note.",
never "run_sync.py" and "runs the sync".

A command that needs a credential the user supplied through the
`connect-external-service` skill's secret card runs under
`python3 system/scripts/with_secrets.py data/.secrets/<name>.env -- <command...>`
(after the `--`), which puts the file's variables in that process's
environment; never read or source the file in the command itself.

A new `--every` routine that is switched on is due at once (so the user sees it work), then on its schedule; a `--once` routine is due at its moment, and one added `--disabled` is not due until it is turned on.
To make it wait a full cadence first, run it now and let that count:
`uv run --no-sync routines run <id> --wait`.

The write is committed for you, by the routines library, staging only that
file. "Couldn't save that change because something else is saving right now"
means another writer held the index; try again in a moment.

## What a skill routine needs

The skill at `.agents/skills/<name>/SKILL.md`, written for an agent that starts
empty each run: every run starts a new agent in the routine's one chat, with
`/<name>` as its first message (the chat app creates the chat from the
`automation` create template on the first run, and raises its window at every
run), so nothing of an earlier run's conversation reaches it; keep anything a
later run needs in a file. Each run after the first begins under a divider,
with the earlier runs readable above it, and a conversation the user starts in
the chat ends when the next run starts. The run ends
when the agent's turn ends, and the first line of the agent's last message is
the run's summary in the list, so end the skill with one plain sentence saying
what was done. When the work could not be done (a sign-in expired, a source
was unreachable, nothing could be fetched), the skill has the agent run
`uv run --no-sync routines report-failure "<one line why>"` before its last
message: the run is then recorded as failed with that line, rather than as a
success. An agent that asks the user a question marks the run "Needs
you" and tells the user through the Imbue Studio feed; past the timeout the
turn is interrupted.

## See, change, run, pause, remove

```bash
uv run --no-sync routines list                      # every routine: health, schedule, next run, last run
uv run --no-sync routines show <id>                 # one routine with its recent runs
uv run --no-sync routines runs <id>                 # its recent runs
uv run --no-sync routines log <id> [<run id>]       # a run's output, the latest by default
uv run --no-sync routines edit <id> --every 2h      # any of the add flags; the rest stays
uv run --no-sync routines edit <id> --every 2h --at ""   # an empty --at, --days or --app clears the field (a kept 7:30 refuses a 2h cadence)
uv run --no-sync routines run <id> --wait           # run it now and report the outcome
uv run --no-sync routines disable <id>              # pause: nothing runs until it is enabled
uv run --no-sync routines enable <id>
uv run --no-sync routines remove <id>               # delete it (refused while a run is going); its chat stays in the chat list
```

To see a routine fail or work, run it with `routines run <id> --wait`, never
its command directly. That run is recorded, gets the routine's environment,
and is recorded as your chat's (its run page says so and links the chat), so
the history tells your test runs from the user's and the schedule's. A
command run by hand has no run of its own: in a routine's chat, a
`routines report-failure` it makes lands on that chat's routine.

`--format json` on `list`, `show` and `runs` is for scripts. A routine's
health is one word: Working, Failing (its last runs failed; the runner retries
after `retry_after`), Overdue (it should have run and did not, which means the
tick is not running), Needs you (its agent waits on the user), Broken (its
file does not validate; `show <id>`, or `list --format json`, says why), Not
run yet, Done (a one-off that ran), or Off.

## Routines that belong to an app

A routine whose file is inside an app (`system/apps/<package>/routines/`) is
part of that app: it goes wherever the app goes, and an app someone else
published brings its routines with it. It is listed, run, paused and watched
like any other, with the same commands. The user can change when it runs and
whether it runs, and the schedule they choose is kept in the routine's state,
not in the app's file. Everything else (another field, removing it) is a
change to the app, which the `routines` command refuses. Before you change or
remove such a routine, or explain one to the user, read
`references/app-routines.md`.

If two files give the same id (one under `system/routines/` and one inside an
app, or in two apps), the routine shows as Broken with both paths and does not
run; rename or delete one of the files.

## How it runs

One cron line, written at every boot, runs `routines tick` once a minute. The
tick starts every routine that is due, in a process of its own, and closes off
runs whose process is gone. A run holds the routine's lock for its whole
length, so a second run (scheduled or manual) is refused while one is going.
Missed windows catch up once when the workspace is back, never replayed. Every
run's output is streamed to `data/.state/routines/<id>/runs/<run id>/log`, and
the run ledger is `data/.state/routines/events/runs/events.jsonl`. After
`notify_after_failures` failures in a row the user is told once through the
Imbue Studio feed, and once more when the routine works again.

A command may write `$ROUTINES_RUN_DIR/result.json` with a one-line
`summary` (shown in the list) and `links` for the run page. A command whose
work failed exits non-zero. One that carries on past the failure (it keeps its
last good copy, say) still ends its run failed, not as a success that changed
nothing: it exits non-zero once it is done, or runs
`uv run --no-sync routines report-failure "<one line why>"` as its last step
before it exits 0, which also gives the run that line. That command adds to
`result.json`, so a command that writes that file writes it first.

### Write every run to be safe to run again

A run can stop partway and run again from the start: a failed attempt is
retried after `retry_after`, a run past its timeout is stopped, a restart cuts
off whatever was running, and while the workspace's update applies routines
are paused (no run starts, and Run now is refused) and a run in flight is
stopped and run again once the update is done. So write a command, or a
routine's skill, so that a second run after a partial one does no harm: keep a
record of what it has already done that matters (sent, posted, charged,
written) in the routine's own state (a file under `data/.skills/<name>/` or
the app's `data/.apps/<name>/`), and check it before doing that again.

A run that takes over one the update's pause stopped has the stopped run's id
in `$ROUTINES_RESUMES_RUN_ID` (empty otherwise), so a command that keeps its
own progress can pick up where that run was. A skill routine needs nothing:
its chat was paused with the rest of the workspace's chats and carries on
after the update, and the new run waits on that turn instead of starting
another.

`$ROUTINES_TRIGGER` says what started a command's run: `scheduled` or
`manual` (Run now in the app, or `routines run`), so a job can behave
differently when the user runs it by hand. A skill run finds the same in
`uv run --no-sync routines runs <id> --limit 1 --format json`, whose newest
record is its own run (`outcome` null, `trigger` `SCHEDULED` or `MANUAL`).

Full reference: `system/libs/routines/README.md`.

## The Caretaker

The built-in "Nightly check-up" is the routine `caretaker`
(`system/routines/caretaker.toml`), on by default. Its check (`caretaker
check`, `system/services/caretaker/`) runs each night when quiet hours open,
looks at the workspace's services, logs, disk, memory guard, the other
routines and the creations no harden pass has covered, and wakes the
Caretaker's chat only when there is something to do (or once, to introduce
itself and ask whether the user wants it). It changes nothing before the user
says yes. Do not retime it with `routines edit`: its time of day follows the
workspace's quiet hours, which `uv run --no-sync caretaker quiet-hours set
<start hour> <end hour>` moves. The user turns it off by telling the Caretaker
in its chat, or from the Routines app; never turn it off or on for them
unasked.
