# Routines

Status: agreed design (2026-10-20), implemented on `mngr/add-routines-app`.
Audience: implementers of the routines library (`system/libs/routines`), the Routines app (`system/apps/routines`), the bootstrap, the Caretaker, the `build-app` and `update-app` skills, and the one change in the Imbue Studio desktop app.

A routine is something in a workspace that runs on a schedule.
This spec replaces the hand-written cron entries, the `run_job.sh` runner, the `run_automation.sh` wake script, and the three Caretaker skills with one library, one command, and one app, so that the user can see everything that runs on its own, turn it on and off, run it by hand, and find out when it breaks.

- **Part A: the library.** Typed routine definitions, one scheduler, one runner for command runs and skill runs, one state store, and one run ledger.
- **Part B: the command.** `routines`, the only way an agent creates, changes, or runs a routine.
- **Part C: the app.** Routines, a built-in app listing every routine with its health, next run, and history, with run-now, on/off, reschedule, and fix controls.
- **Part D: the Caretaker.** An ordinary routine, on by default, whose check reads the ledger.
- **Part E: notifications.** The runner tells the user through the Imbue Studio feed when a routine keeps failing, needs them, or recovers.

## 1. Background

Facts this design builds on, as of `main` at `2cf9763de` (2026-10-20).

- Recurring work runs through the stock cron daemon (`system/supervisord.conf.d/cron.conf`).
  Each job is a drop-in under `/etc/cron.d/`, reinstalled at every boot from its durable copy under `data/.state/cron.d/` by the bootstrap (`_install_runtime_cron_entries` in `system/libs/bootstrap/src/bootstrap/manager.py`).
  The bootstrap also writes the one code-owned entry, the update-apply recovery guard, straight into `/etc/cron.d/` at every boot.
- A job that must not be missed is an every-minute cron line that hands the decision to `system/libs/automations/run_job.sh`, which keeps `last_attempt`, `last_success`, and `failures` under `data/.state/jobs/<id>/`, runs the command once per `--every` interval (optionally at an `--at` hour), catches up after downtime, and retries a failed run after `--retry-after`.
  Every cron line is prefixed with `system/libs/automations/with_agent_env.sh`, which rebuilds the agent environment cron scrubs.
- An automation is a skill run on a schedule: `run_automation.sh <skill>` creates a singleton agent labelled `automation=<skill>` from the `automation` create template, and on later runs sends `/clear`, sleeps two seconds, and sends `/<skill>` through `system/scripts/message_chat.py`.
  The agent's outcome is not observed.
- The Caretaker is that pattern with a deterministic gate: `system/services/caretaker/caretaker_check.sh` looks for failing services, fresh error output, a full disk, and memory-guard sheds, and wakes the `caretaker` agent (its own create template, its own skill) only with findings or on its first run.
  It is off by default; the `enable-caretaker` and `disable-caretaker` skills write and remove its cron entry.
- The `manage-scheduled-tasks` skill is the only instruction agents have for scheduling, and it asks them to hand-write cron lines, choose between the runner and a plain cron line, and keep two copies of each entry.
- The chat app owns the chats and knows what each is doing: `GET /api/agents` answers every agent with its `chat_id` and `is_busy`, the `ChatSnapshot` status (`working`, `background`, `idle`, `attention`, `stopped`, `interrupted`, `error`) is what the chat list draws, and `POST /api/chats/<chat-id>/stop`, `start`, `interrupt`, and `message` act on a chat.
  `system/scripts/message_chat.py` sends to a chat by id and revives a stopped agent on send; `system/scripts/message_chat.py --create` makes a chat the way the launcher does.
- A chat agent notifies the user through `POST /api/v1/agents/<agent-id>/notifications` on the Imbue Studio app, via the latchkey gateway, with `message`, an optional `title`, and `watched_by` (`.agents/skills/notify-user/scripts/notify_user.py`).
  The feed resolves the entry's destination from the agent's chat: a click lands in that chat.
  There is no way to send the user to an app page.
- A built-in app is a Flask program with an `app.toml` manifest, run from the workspace venv, registered through `forward_port.py`, serving an OpenAPI document through the app SDK (`imbue.app_sdk`); the ones with a real interface (the shell, the chat, Getting Started, Files) are Mithril and Tailwind builds in the npm workspace at `system/package.json` over `system/libs/workspace_ui`.
  System Monitor (`system/apps/system_monitor`) is the reference for an app that reads machine state and stores nothing.
- A published template that users adopted, `nicholasgjokaj-star/routines`, showed the value of one window over everything scheduled, with plain-language rows, automatic-versus-manual runs, next-run times, problems sorted first, a run-in-flight indicator, and a Fix button that hands an agent the evidence.
  It recovered all of it by parsing cron command lines, kept history only for jobs an agent remembered to wrap, modelled only cron commands, could not notify, and matched none of the workspace's conventions.
  This spec keeps its ideas and none of its mechanisms.

## 2. Decisions

1. **One concept.** A routine is something that runs on a schedule and then exits.
   Services that run continuously are not routines; they stay under supervisord and System Monitor.
   An app that needs periodic work makes it a routine instead of a loop inside its service.
2. **The definition is the source of truth.** Each routine is one TOML file, tracked in git like an app or a skill.
   Cron holds one line for the whole workspace and no routine is ever written to it.
   A routine an app owns is defined inside the app's directory, and that file is the app's: what the user changes about such a routine is kept in its state (section 4.1).
3. **One runner, one state store, one ledger.** Scheduled runs and manual runs take the same code path; the trigger is a field.
   The runner records every run, so history needs no cooperation from the routine.
4. **Two ways to say what runs, one path.** A routine runs a command or a skill.
   A skill routine is sugar for a command that starts a new recurrence of the routine's chat, waits for the turn to end, and records the chat.
5. **The chat app is the oracle for a skill run.** Whether the agent is done, blocked, or still going is read from the chat app, which already knows; the runner never guesses from transcripts or sleeps.
6. **Failure has two layers.** The runner notifies the user through the feed with no judgement of its own beyond counting; the Caretaker is the agent that investigates, on a schedule, when it is on.
7. **The Caretaker is a routine.** It has no create template, no cron entry, and no enabling skill of its own.
8. **The on/off switch is state, not a file edit.** The definition carries the default; the user's choice lives under `data/.state`, like stopping a supervised program.
9. **Nothing moves into mngr.** The library imports nothing from mngr, and runs `mngr` only to find the chat a routine had before routines ran on recurring chats (section 6.4); the chat app creates every agent of a routine's chat.
10. **No cron expressions.** An interval, a time of day, a set of weekdays, a day of the month, or a single moment covers every schedule the template documents today.

## 3. Vocabulary

- **Routine**: a definition file plus its state.
  Its **id** is the file's stem.
- **Definition**: `system/routines/<id>.toml`, or `system/apps/<package>/routines/<id>.toml` for a routine an app owns, the tracked record of what the routine is and when it runs.
- **Schedule**: the part of the definition that says when.
- **Run**: one execution of the routine, with a **run id**, a **trigger** (`scheduled` or `manual`), an **outcome**, a log, and optionally a chat; a manual run a chat's agent started also names that **requesting chat**.
- **Command run**: a run that executes a process.
  **Skill run**: a run that starts a new recurrence of the routine's chat with a slash command and waits for the turn.
- **Recurrence**: one run's part of a routine's chat: a new agent in the same chat, holding none of the earlier runs' context; every run after the first begins below a divider that carries its number and the time it began (the chat app's recurring chats, `system/apps/chat/README.md`).
- **State**: `data/.state/routines/<id>/state.json`, what the runner knows about the routine on this machine.
- **Ledger**: the run events under `data/.state/routines/events/runs/events.jsonl`.
- **Health**: the one word the app and the CLI say about a routine, derived from its state and schedule (section 7.4).
- **Tick**: the once-a-minute pass that starts every run that is due.

## 4. The definition file

One routine per file, `system/routines/<id>.toml`, or `system/apps/<package>/routines/<id>.toml` for a routine an app owns (section 4.1).
The root `routines` symlink points at `system/routines` beside `apps` and `skills`.
The id matches `[a-z0-9][a-z0-9-]{0,62}` so it can name a chat, a log file, and a path segment unchanged.

```toml
title = "Morning inbox digest"
what = "Reads new mail and writes a short summary note."
every = "1d"
at = "07:30"
skill = "inbox-digest"
```

Every field:

| Field                   | Required                  | Meaning                                                                                  |
| ----------------------- | ------------------------- | ---------------------------------------------------------------------------------------- |
| `title`                 | yes                       | What the user sees it called.                                                            |
| `what`                  | yes                       | One sentence saying what it does for the user.                                           |
| `every`                 | one of `every`, `once`    | The cadence: a whole number and a unit, `m`, `h`, `d`, `w`, or `mo`; a minute or longer. |
| `at`                    | no                        | The local time of day a run is due, `HH:MM`; only with a cadence of a day or longer.     |
| `days`                  | no                        | The weekdays a run may start, `mon` to `sun`; with any cadence.                          |
| `day_of_month`          | no                        | The day of the month a run is due, 1 to 31; only with a cadence in months.               |
| `once`                  | one of `every`, `once`    | A single local moment, `YYYY-MM-DDTHH:MM`; the routine is done after one successful run. |
| `command`               | one of `command`, `skill` | The argv to run from the repo root.                                                      |
| `skill`                 | one of `command`, `skill` | The skill to run in the routine's chat.                                                  |
| `enabled`               | no                        | The default switch, `true` unless set.                                                   |
| `timeout`               | no                        | How long a run may take, a duration as above (`s` is allowed here); `1h` unless set.     |
| `retry_after`           | no                        | How long after a failed run the next attempt may start; `2m` unless set.                 |
| `notify_after_failures` | no                        | Consecutive failures before the feed is told; `3` unless set, `0` never.                 |
| `app`                   | no                        | The name of the app this routine belongs to, for grouping and for the Fix brief.         |

`at`, `days`, and `day_of_month` go with `every` only; a `once` moment carries its own time.
The library validates a definition with a pydantic model on every read; a file that fails validation is listed as broken with its reason and never run.
Writes go through `tomlkit` so a comment an agent left survives an edit.
A definition is written only by the library, which the CLI (section 9) and the app (section 10) both call, and the library commits each write it makes, staging that one file, with a message naming the routine and the change ("routines: change the schedule of inbox-digest").
The app's schedule editor has no agent to commit for it, and an agent that calls the CLI gets the commit for free; git is invisible plumbing to the user either way.
The commit stages that one file and commits it with `git commit --only`, so another agent's half-staged work is never swept up; a commit refused because the index is locked or a merge is in progress is retried once after a second, and when it still fails the file stays written and the user sees "Couldn't save that change because something else is saving right now. Try again in a moment." (the next write of the file commits both).
The commit identity is the library's own, not whichever chat happens to be open.

### 4.1 Routines an app owns

A user app is one directory, `system/apps/<package>/`, which may be installed from someone else's repository, and the routines it owns are the files under its `routines/`.
The library reads `system/apps/*/routines/*.toml` beside `system/routines/*.toml` and lists the union by file name.
A routine id is unique across the workspace: an id that more than one file has is listed once, as broken, with a reason naming every file, and it is neither run nor changed until one file is left.

The library never rewrites or deletes a file inside an app's directory, since that would leave an installed app modified and in conflict with its next update.

- **A reschedule is state.** The schedule the user picks is written to the routine's state as `schedule_override`, with no write to the definition and no commit.
  The routine runs on the override while there is one and on its definition's schedule otherwise; every reader of a schedule (the due computation, the words the rows show, the tick, the schedule editor) takes it through `effective_routine` in `schedule.py`.
  Rescheduling the routine back to exactly its definition's schedule clears the override, so the routine follows its app again.
  A routine under `system/routines` is rescheduled by rewriting and committing its file, which drops any override its state holds.
  A program may still move one of the workspace's routines without a commit, through the service's `keep_schedule_in_state`, which sets the override for any routine; adding a routine drops an override an earlier routine of its id left.
- **Any other change is a change to the app.** `routines edit` of a field that is not part of the schedule, and `routines remove`, are refused with `AppOwnedRoutineError`, which names the app's directory and the file to change there.
- **The switch is state for every routine** (decision 8), so turning an app's routine off needs nothing more.
- **A row says whose the routine is.** `RoutineRow` carries four fields, built in `build_row` from the routine as its file has it and its state, so the command's JSON and the app's API both have them:

  | Field                   | Meaning                                                                                                                                                                                                                                                                                                                                     |
  | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
  | `owning_app`            | The app whose directory holds the definition file: the name the workspace's record of the app (`system/config/apps/<name>.toml`) gives that directory, else the directory's own name; null for a routine under `system/routines`. Read from where the file is, not from the definition's `app` field, which the row still carries as `app`. |
  | `is_schedule_only`      | True for a routine an app owns: its schedule and its switch are all that can be changed.                                                                                                                                                                                                                                                    |
  | `has_schedule_override` | True while the state holds a `schedule_override` for a readable routine an app owns.                                                                                                                                                                                                                                                        |
  | `app_schedule_text`     | The definition's own schedule in words while the override is in place; null otherwise.                                                                                                                                                                                                                                                      |

- **`routines add --app <name>`** writes the new definition into `system/apps/<package>/routines/` and commits it there, when `<name>` is a user app: the workspace has a record of it, `system/config/apps/<name>.toml`, and the directory that record names as its `package` exists.
  For any other name (a built-in app, or no app) the definition goes under `system/routines`, with `app` kept for grouping.

## 5. Schedules and due computation

Time inside the library is UTC-aware everywhere.
A definition's `at`, `once`, and `days` are in the container's local time zone, which the bootstrap sets to the user's; the library converts at the boundary.
All arithmetic is in `schedule.py` as pure functions of the definition, the state, and `now`.
The definition these functions are given is the routine as it runs: its definition with the `schedule_override` in place of the file's schedule when the state has one (section 4.1).

### 5.1 The next due moment

`next_due(definition, state, now)` answers the earliest moment at or after which a scheduled run may start, or `None` for a routine that is done.
Rules 1 and 2 give the due moment outright and rules 3 to 5 compose it, in order; rule 6 then floors whichever of them answered, so a routine that has never succeeded, or a `once` routine, is retried after `retry_after` too, not on every tick.
Before all of them, a routine whose state keeps a run the update's pause stopped (`paused_run`, section 6.6) is due now.

1. A routine with `once` is due at that moment while it has never succeeded, and done once it has.
2. A routine that has never succeeded is due now.
3. Otherwise the base is the last success plus the cadence.
   A cadence in months steps the calendar month and clamps the day to the month's last day when it must; `day_of_month` then pins the day.
4. With `at`, the due moment is the base's date at that time, the window being a calendar day: a run that succeeded at 07:04 is due again tomorrow at 07:30, not at 07:04 plus a day.
   The day is the one the successful run started on (`last_success_started_at`), so a run that crosses midnight claims no second day; a state written before that moment was kept counts from the finish.
   Without `at`, the due moment is the base itself.
5. With `days`, a due moment on a weekday not listed moves to the next listed weekday, keeping the time of day.
6. A failed or interrupted attempt (last attempt after last success) floors the due moment at the last attempt plus `retry_after`.

Catch-up follows from step 3: a workspace off for three days finds the routine due the moment it is back and runs it once, after which the next due moment is counted from that success.
Missed windows are never replayed.

### 5.2 Health thresholds

A routine is **overdue** when now is past its due moment by more than the margin and no run is in flight.
The margin is the smaller of half the cadence and one day, and never under five minutes; a `once` routine's margin is five minutes.
The tick runs a due routine within a minute, so overdue means the tick is not running or the runner keeps failing to start it, which is worth a different word from failing.

### 5.3 Describing a schedule

`describe_schedule(definition)` renders the schedule in the words the rows show: "Every 15 minutes", "Every day at 7:30 am", "Every Monday and Friday at 9:00 am", "Monthly on the 1st at midnight", "Once, Nov 3 at 3:00 pm".
`describe_next(due, now)` renders the due moment relative to today.
Both are pinned by inline-snapshot tests.

## 6. The runner

The library is `system/libs/routines`, a uv workspace member in the root venv, with the console script `routines`.
`with_agent_env.sh` moves into it from `system/libs/automations`; only its header's usage example changes, to describe the tick.

### 6.1 The tick

The bootstrap writes one code-owned entry into `/etc/cron.d/routines` at every boot, beside the recovery guard (the `data/.state/cron.d` install keeps running for whatever the migration of section 12 leaves there):

```
MNGR_HOST_DIR=/home/user/.mngr
* * * * *   root   /home/user/workspace/system/libs/routines/with_agent_env.sh uv run --no-sync routines tick >> /var/log/supervisor/routines-tick.log 2>&1
```

The first line is the boot's own `MNGR_HOST_DIR`, which cron would otherwise scrub: the wrapper reads the agent environment from files inside that directory, and a host need not keep it at the container's `/home/user/.mngr`.

`routines tick`:

1. Takes the tick lock (`data/.state/routines/tick.lock`, `flock -n`) and exits silently if held.
2. Reaps: for every state whose `current_run` names a pid that is gone, or whose start time (`/proc/<pid>/stat`, recorded beside the pid as `chat_background_tasks` records it for its markers, so a reused pid never passes) is not the one recorded, first stops the command's process group if the state recorded one and it still runs (a dead runner's command must not run beside the next run), then writes a `run_finished` event with outcome `interrupted` and closes the books as for a failed attempt: the streak grows and the notification rules of section 8 apply (section 7.2).
3. Reads every definition.
   For each that is enabled, not running, and due, spawns `routines run <id> --trigger scheduled` detached (its own session, the run's log as stdout and stderr) and moves on.
   While routines are paused for the workspace's update (section 6.6) it spawns none.
4. Once a day, by the stamp in `data/.state/routines/housekeeping.json`, rotates the ledger and prunes old run directories (section 7.2).
5. Exits.
   A tick never waits on a run.

The tick's own output is a line per spawned run, a line per reaped run, and a line saying so while routines are paused for the update (section 6.6); nothing while idle.

### 6.2 A run

`routines run <id> --trigger scheduled|manual`:

1. Takes the routine's lock (`data/.state/routines/<id>/run.lock`, `flock -n`, tried again a few times over half a second so a holder that has it for an instant, such as a removal, does not refuse the run; `state.lock` beside it guards the state file's short writes).
   Held past the tries means a run is in flight: a scheduled run exits silently, a manual run exits 1 saying so.
   Nothing else ever takes the lock to ask whether it is free: whether a run is going is read from the state (a `current_run` whose process is alive), since a probe would refuse a run starting at that instant.
   The switch gates scheduled runs only; a manual run of a routine that is off runs, since the user asked for exactly that.
   While routines are paused for the update (section 6.6) no run starts: a scheduled run exits silently and a manual one exits 1 saying why.
2. Takes the run id the tick or the app minted (or mints one), creates the run directory `data/.state/routines/<id>/runs/<run_id>/`, records the run as `current_run` in the state with this process's pid and start time, and then writes `run_started` to the ledger (the state first, so a runner that dies between the two leaves a run the tick can close off); a command run adds its process group to `current_run` once the command starts.
3. Runs the routine (6.3 or 6.4), streaming output to `<run_dir>/log` as it arrives.
4. Reads `<run_dir>/result.json` if the routine wrote one (6.5).
5. Writes `run_finished` with the outcome, updates the state, and applies the notification rules (section 8).
6. Exits with 0 for a success and 1 otherwise, so a caller with `--wait` can read it.

The run directory is passed to the routine as `ROUTINES_RUN_DIR`, with `ROUTINES_ROUTINE_ID`, `ROUTINES_RUN_ID` and `ROUTINES_TRIGGER` (`scheduled` or `manual`) beside it, and `ROUTINES_RESUMES_RUN_ID` for a run that takes over one the update's pause stopped.

### 6.3 A command run

The argv runs from the repo root with the agent environment, in its own process group, stdout and stderr to the log.
A run past `timeout` has its process group killed and the outcome `timed_out`.
Exit 0 is `succeeded` unless the result file reports the work failed (6.5); anything else is `failed`.

### 6.4 A skill run

`skill = "<name>"` runs the wake below in the runner's own process; `routines wake <name>` is the same wake as a command, which is what the Caretaker's check calls.
Inside a run (`ROUTINES_RUN_ID` set) the wake attaches the chat to that run and records an agent that waits on the user on it exactly as a skill run does (`run_blocked`, the state, the notification); outside one it is a plain wake that only keeps the chat, with its own exit code.
The agent in the chat is handed none of the run's environment, so a skill that behaves differently for a run started by hand reads the trigger from the ledger: the newest record of `routines runs <id> --limit 1 --format json` is the run in flight (`outcome` null, `trigger` `SCHEDULED` or `MANUAL`).

A routine's chat is a recurring chat of the chat app, under the key `routine:<id>`: one chat for the routine's whole life, in which each run is a new recurrence, a new agent that holds none of the earlier runs' context; every run after the first begins below a divider, with the earlier runs readable above it.
The chat app creates the chat, replaces its agent at each run, and raises its window; the wake makes one call and reads the answer.

1. **Start the recurrence.** `POST /api/recurring-chats/routine:<id>/recurrences` on the chat app, with:
   - the recipe: the routine's title, the `automation` create template, and the labels `routine=<id>` and `workspace=<workspace>`, the services agent's `workspace` label or else the host's name (no `workspace` label when neither is known);
   - `/<skill>` as the opening message;
   - `interrupt` true, so a run that finds the previous one still going replaces it;
   - no account, so the chat stays on the account it is on, and a chat the call creates gets the account any new chat gets;
   - a request id that every attempt of the call carries: a skill run's own run id, and for `routines wake` an id each process mints once, so that two wakes inside one command run start two recurrences;
   - `adopt_chat_id`, the chat the routine had before it had a key (below).

   The call answers once the new agent has taken the opening message.

2. **Read the answer.**

   | Answer                                                                                                                                                                     | The run                                                                                                                                                                                                          |
   | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
   | `started`                                                                                                                                                                  | Goes on to step 3. When the answer says a busy recurrence was replaced, the run notes `restarted_previous_run`, a warning in the row and the run page, since it means the routine's timeout or cadence is wrong. |
   | `refused`, reason `converging`                                                                                                                                             | The chat is in the middle of a change: a switch of provider, or another call. The wake asks again every five seconds.                                                                                            |
   | `refused`, reason `not_adoptable`                                                                                                                                          | The chat offered to take up may not be taken up. The wake asks again without it: the routine gets a new chat, and the old one stays as it is.                                                                    |
   | `refused` for any other reason, or `failed`                                                                                                                                | `failed`, and the summary is the chat app's `detail`.                                                                                                                                                            |
   | No answer: the chat app cannot be reached, says it is not ready for 30 seconds, or has no such route (an older chat app, still running while an update replaces its files) | The wake asks again with the same request id, which gets the first attempt's answer when that one started.                                                                                                       |

   Asking again stops at the run's deadline, and the run is then `timed_out`, its summary what held the recurrence up.
   When that was a route the chat app does not have, the run is `failed` instead, and its summary names the route: a route still missing at the deadline was never coming.

3. **Wait for the turn.** Poll the chat's snapshot (`GET /api/chats`) every second.
   The turn is over when the status is `idle` and the transcript (`GET /api/chats/<id>/events`) holds an agent message after the event that opens the recurrence (the answer's `opening_event_id`; when it names none, as in a chat the call created, anywhere from the transcript's start); that is `succeeded`.
   `stopped`, `interrupted` (the agent's process died mid-turn) or `error`, or a chat the list does not show, is `failed`; but until the chat has read anything else, a chat the list does not show or reads `stopped` gets a minute, created or replaced alike, since it runs on a new agent that may still be starting.
   `attention` writes a `run_blocked` event once (the user must answer the agent) and keeps waiting, so a run the user unblocks can still end well.
   An agent still `idle` with no answer a minute after the call answered never started, and one that worked and then sat `idle` for a minute with no answer finished without answering; both are `failed` with the summary saying so.
   A chat app that cannot be reached for more than two minutes fails the run.
   Past `timeout`, interrupt the chat (`POST .../interrupt`) and end the run `timed_out`.
4. **Summarize.** The run's summary is the first line of that last agent message, cut at 200 characters.
   An agent whose work failed reports it before that message with `routines report-failure "<why>"`, which finds the routine whose chat it is in (`MINDS_CHAT_ID` against each routine's state) and leaves `failure-report.json` in that routine's state directory.
   The wake clears any such report before it starts the turn, and one there once the agent has answered ends the run `failed`, with the report's line as the summary.

**The chat to take up.** A routine that ran before recurring chats has a chat already, and its first call takes that chat up under the key rather than leaving it behind.
Each call offers the chat the routine's state names, when the chat app lists it, else the chat of an agent that still carries the routine (`mngr list --include 'labels.routine == "<id>" || labels.automation == "<id>"'`, the second being the retired runner's label), else nothing.
The chat app ignores the offer once the key has a chat, and the call then starts that chat's next recurrence; it ignores it too when it names no chat the chat app knows, and the call then creates a new chat.
A chat taken up keeps its title, and its earlier runs, which read as its recurrence 1, stay above the divider of its next run, recurrence 2.
The lookup is marked `CLEANUP:` for removal once the oldest release the desktop app updates in place carries recurring chats.

The chat shows in the chat list like any chat, under its title, and the run page links to it.

### 6.5 The result file

A command may write `$ROUTINES_RUN_DIR/result.json` before it exits: `{"summary": "<one line>", "links": [{"label": "...", "url": "..."}]}`.
The summary is the line the row and the history show for the run ("Nothing new", "3 messages summarized"); without it the row shows the outcome alone.
Links are shown on the run page.
A command whose work failed although it exits 0 (it carried on past the failure) adds `"outcome": "FAILED"`, which `routines report-failure "<why>"` merges in with the summary; the run is then `failed`. No other outcome is read after an exit of 0, and none turns a non-zero exit into a success.
A skill run has no result file; its summary is the agent's last message (6.4), which is what the agent would have written anyway, and its failure report is the one 6.4 describes.

### 6.6 The pause around an update's apply

Every apply restarts the workspace's services, which stops every process carrying the services agent's id, and every routine run carries it (the env wrapper restores that agent's environment).
So routines do not run while an update applies.
`routines pause-for-update`, which update-self's `run-status stop-chats` runs before it stops the chats, writes `data/.state/routines/update-pause.json` naming the update run under way (its run record's lead and start), then, holding the tick lock so that no tick reaps a run it is stopping, stops every run in flight: its runner first, so the run records no ending of its own, then whatever of its command's process group is left, as the reaper does.
Each such run is closed `paused`: it counts toward no streak, tells the feed nothing, and is kept in the state as `paused_run`, with the chat's turn it was waiting on (`current_run.wake`, which a wake records when its recurrence starts).
`routines resume-after-update`, which `run-status resume-chats` runs after it brings the chats back, removes the file.
A pause is in force only while the update run it names is under way: its record still names it, with no verdict, and its lead is still there (`workspace_update_control.dispatcher.is_run_in_flight`); the tick removes one that is not, so a lead that dies leaves no routine paused for good.

The run after a pause is due at once (section 5.1) and takes the paused run over: its `current_run.resumes` holds it, `run_started` names it as `resumes_run_id`, and a command run gets its id as `ROUTINES_RESUMES_RUN_ID`.
A wake in that run, for the same routine's chat, waits on the turn the paused run was waiting on while the chat is still at it or has answered it since, instead of starting a new recurrence that would interrupt the agent the update brought back; a chat that is neither gets a new recurrence.
A wake that waits on such a turn keeps the failure report the turn has left (6.4), which it clears only before a recurrence it starts.
A command that keeps progress of its own can pick up from the run it takes over (the Caretaker goes on with that run's wait for the update); any other starts over, which is why a routine is written to be safe to run again (the `manage-routines` skill).

## 7. State and run records

### 7.1 State

`data/.state/routines/<id>/state.json`, one pydantic model, rewritten whole by the runner under the routine's lock:

```json
{
  "is_enabled": true,
  "schedule_override": null,
  "chat_id": "agent-...",
  "last_started_at": "2026-10-20T14:30:00.000000+00:00",
  "last_succeeded_at": "2026-10-20T14:30:12.000000+00:00",
  "last_success_started_at": "2026-10-20T14:30:00.000000+00:00",
  "consecutive_failures": 0,
  "is_failure_notified": false,
  "current_run": null,
  "last_run": {"run_id": "...", "trigger": "SCHEDULED", "kind": "SKILL", "outcome": "SUCCEEDED", "summary": "3 messages summarized", "started_at": "...", "finished_at": "...", "warnings": []}
}
```

`is_enabled` is null until the user flips the switch; the definition's `enabled` applies while it is.
`schedule_override` is null unless the user has rescheduled a routine an app owns, or a program kept a schedule for a routine through `keep_schedule_in_state`, when it holds the schedule fields (`every`, `at`, `days`, `day_of_month`, `once`) the routine runs on in place of its definition's (section 4.1); a state file written before the field existed reads as null.
`current_run` carries the run id, the pid, the trigger, the requesting chat, and when it started, with the chat's turn it waits on (`wake`) and the paused run it takes over (`resumes`); `last_run` keeps the requesting chat too; `paused_run` is the run the update's pause stopped, until the next run takes it over (section 6.6).
Every write to the file, the switch included, goes through the library under the routine's lock, so the app and a run never race on it.
Deleting a routine's state directory resets it; deleting `last_succeeded_at` makes it due.

### 7.2 The ledger

`data/.state/routines/events/runs/events.jsonl`, append-only, one event per line under the `imbue_common` `EventEnvelope` (`timestamp`, `type`, `event_id`, `source` = `runs`), every event carrying `routine_id` and `run_id`:

- `run_started`: `trigger` (`SCHEDULED` or `MANUAL`), `requesting_chat_id` (the chat whose agent started a manual run, else null), `kind` (`COMMAND` or `SKILL`), `command`, and `resumes_run_id` for a run that takes over a paused one.
- `run_blocked`: a skill run's agent is waiting on the user.
- `run_finished`: `outcome` (`SUCCEEDED`, `FAILED`, `TIMED_OUT`, `INTERRUPTED`, `PAUSED`), `exit_code`, `duration_seconds`, `summary`, `chat_id`, `warnings`, `output_tail` (the log's last 4 KB).

Every enum value is written in upper case, as the JSON of the state, the ledger, the command and the API all carry it.

Readers take the file from its tail and stop once they have what they need; the app never reads the whole file for one routine.
The tick's daily housekeeping (6.1) rotates the file past 16 MB to `events.<date>.jsonl.gz` and prunes run directories older than 90 days.
Appends and the rotation take `ledger.lock` beside the file, since runs append from processes of their own; readers take nothing and read from the tail.
Every event is self-describing, so the per-routine run directory is a convenience and the ledger is the record.

### 7.3 The log

`<run_dir>/log` holds everything the routine printed, unprocessed.
It is the raw record behind every derived field; the run page and `routines log` show its last 200 KB as is, and the run's `/log` route the whole of it.

### 7.4 Health

One enum, matched exhaustively everywhere it is read; the first row that holds wins:

| Health        | When                                      |
| ------------- | ----------------------------------------- |
| `BROKEN`      | The definition does not validate.         |
| `OFF`         | The switch is off.                        |
| `DONE`        | A `once` routine that has succeeded.      |
| `NEEDS_USER`  | The run in flight is blocked on the user. |
| `FAILING`     | `consecutive_failures` is above zero.     |
| `OVERDUE`     | Section 5.2.                              |
| `NOT_RUN_YET` | No run has finished.                      |
| `WORKING`     | None of the above.                        |

Whether a run is in flight is a separate flag beside the health, because a failing routine can be mid-retry and the row has to say both.

## 8. Failure handling and notifications

The runner, at the end of every run, applies three rules against the state:

1. **Failing.** When `consecutive_failures` reaches `notify_after_failures` and `is_failure_notified` is false, post a notification (headed "Morning inbox digest", saying "Morning inbox digest has failed 3 times in a row.") and set the flag.
   A streak notifies once.
2. **Recovered.** When a run succeeds and `is_failure_notified` is true, post ("Morning inbox digest is working again.") and clear the flag.
   The flag moves only when the app took the post; a post that did not go out is noted in the run's log and tried again after the next run.
3. **Blocked.** On `run_blocked`, post ("Morning inbox digest needs you.") once per run.

A run the update's pause stopped (section 6.6) applies none of them: it is neither a failure nor a success.

A notification is `POST /api/v1/agents/<MNGR_AGENT_ID>/notifications` through the latchkey gateway, as `notify_user.py` does (without `watched_by`: the sender is not a chat), from the services agent's environment the env wrapper restores, headed by the routine's title and with a `destination` naming the routine's page (section 14).
The services agent is not a chat, so the desktop must not treat the entry as a chat's message; section 14 covers that.
A gateway that is not there, or an app that refuses, is a warning in the run's log and nothing else; a notification never fails a run.

The Caretaker's check (section 11) is the other layer: it reads the listing for routines that are failing, overdue, broken or waiting on the user, and the command routines whose runs keep succeeding while their logs report failures, and wakes its agent with them.

## 9. The command

`routines`, a `click` group, the agent-facing surface and what the app calls.
`list`, `show` and `runs` answer `--format json` for scripts; `run` prints its receipt as JSON.
The rows `list` and `show` answer in JSON carry the four fields of section 4.1 that say which app owns a routine.

| Command                                                                                                                                                                                         | Does                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `routines list`                                                                                                                                                                                 | Every routine with health, schedule, next run, last run.                                                                                                                                                                                                                                                                                                                                                                                                    |
| `routines show <id>`                                                                                                                                                                            | One routine with its recent runs.                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `routines add <id> --title --what (--every \| --once) [--at] [--days] [--day-of-month] (--skill \| -- <command...>) [--app] [--timeout] [--retry-after] [--notify-after-failures] [--disabled]` | Writes the definition after validating it; refuses an id that exists. With `--app` naming a user app, the file goes into that app's `routines/` (section 4.1).                                                                                                                                                                                                                                                                                              |
| `routines edit <id> [same flags]`                                                                                                                                                               | Rewrites the named fields, keeping the rest and the comments. For a routine an app owns, the schedule flags are kept in its state and any other flag is refused (section 4.1).                                                                                                                                                                                                                                                                              |
| `routines enable <id>`, `routines disable <id>`                                                                                                                                                 | Flips the switch in the state.                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `routines run <id> [--wait]`                                                                                                                                                                    | A manual run; without `--wait` it is detached and the command returns the run id. Run by a chat's agent (`MINDS_CHAT_ID` set), the run records that chat as its `requesting_chat_id`; a scheduled run never does. `--trigger scheduled` is the tick's spelling and nobody else's.                                                                                                                                                                           |
| `routines runs <id> [--limit N]`                                                                                                                                                                | The routine's recent runs.                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `routines log <id> [<run_id>]`                                                                                                                                                                  | A run's log, the last run's by default.                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `routines remove <id>`                                                                                                                                                                          | Deletes the definition and the state, keeps the ledger; stops the routine's chat agent if it has one, and never destroys it, since the chat is the user's to read or delete; removes the routine's key from the chat app (`DELETE /api/recurring-chats/routine:<id>`), so the chat stays as an ordinary chat. Each is tried once, a failure is logged, and the removal goes ahead. Refused for a routine an app owns, which is removed by changing the app. |
| `routines wake <skill> [--routine <id>] [--title] [--timeout]`                                                                                                                                  | Section 6.4; inside a run, the wait never reaches past what is left of the run's own time, whatever `--timeout` says.                                                                                                                                                                                                                                                                                                                                       |
| `routines report-failure "<why>"`                                                                                                                                                               | Records that the run's work failed although its command exits 0 or its agent answers: in a command run (`ROUTINES_RUN_DIR` set) it merges `"outcome": "FAILED"` and the line into the result file (6.5); in a routine's chat it leaves the report for that chat's wake (6.4). Refused outside both.                                                                                                                                                         |
| `routines tick`                                                                                                                                                                                 | Section 6.1.                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `routines pause-for-update`, `routines resume-after-update`                                                                                                                                     | Section 6.6; the update's lead runs them.                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `routines migrate-cron`                                                                                                                                                                         | Section 12.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |

`routines add --every 1d --at 07:30 --skill inbox-digest` is the whole of what used to be a skill, a template, a cron line in two copies, and a state directory.

## 10. The app

### 10.1 Manifest and program

`system/apps/routines`, name `routines`, display name "Routines", `priority = "routines"` (a new band in `oom_priority`'s table between `files` at 75 and `getting-started` at 80: it stores nothing of its own, and a shed costs a reload), `critical = false`, `stop_when_no_windows = true`, `launcher_rank = 45`, `system = true` (part of every workspace rather than an app built on it, so the share panel lists it under System and the desktop app's home screen does not count it among the workspace's own apps), `api_schema_path = "/api/schema"`, a default shortcut on `open` in `focus` mode, and a `[preview]` table over the live state, read-only (the library's state is nothing of the app's to copy).
The program registers on port 8050 (no built-in uses it) and runs the `routines-app` entry point, like System Monitor.
The app depends on the library and imports nothing from mngr.

### 10.2 Pages

The frontend is a Mithril and Tailwind build in the npm workspace, over `workspace_ui` (its tokens, `Button`, badges, the Menu, toasts, the app contract, the element context menu), laid out like Files.
One document serves every page; the page routes on its path and reports it through `shell:location`.

- **`/`, the list.** A summary strip (how many routines, how many need attention, the next run), then one row per routine: title and sentence, the schedule and "Next: tomorrow 7:30 am", a health pill, "Last run 3 hours ago, automatic", and the run's summary.
  Rows sort by health, the ones needing attention first (waiting on the user, failing, overdue, broken), then the rest (not run yet, working, done, off), and by title within a health.
  Routines group under the display name of the app they belong to (the listing carries `app_names`, read from the registry): the row's `owning_app` when an app owns the routine, else its `app`; the rest go under "Workspace".
  A text field at the top, "Describe a routine to add", hands "Add a routine: <the text>" to the shell through `startWithText`, so a chat opens on it and the agent, following the `manage-routines` skill, writes the definition.
- **`/<id>`, the routine.** The definition in plain words, the controls (Run now, On/Off, Change schedule, Fix it, Remove), and the run history: one row per run with when, trigger, outcome, duration and summary, the whole row a link to the run's page as a routine's row on the list is to the routine's (the chat is linked from the run's page).
  Change schedule opens a dialog with the same fields as the CLI (a number and a unit, a time, weekdays, a day of the month) and previews the sentence it will read as.
  A routine an app owns (`is_schedule_only`) names that app and says that only its schedule and its switch can be changed here, and has no Remove; while the user's schedule is in place of the app's (`has_schedule_override`) the page shows the app's (`app_schedule_text`) and offers "Back to the app's schedule".
- **`/<id>/runs/<run_id>`, the run.** The finished event's fields and the log, rendered as is and scrolled to its end. A run a chat's agent started says it was started from a chat, not by the user, and links that chat.
- **`/<id>/runs/<run_id>/log`, the whole log.** The run's entire log under the same navigation header, where the run page shows only the end of a long one.
- The phone layout stacks the row's cells; the controls wrap into as many rows as the width takes.

Fix it builds a brief from the routine, its last runs, and the last finished run's log, and opens a chat on it through the chat app's create route (`message_chat.create_through_chat_app`, the call behind `message_chat.py --create`) with `auto_open=true`, as the reference template did; the brief links the routine's page.

### 10.3 API

Typed routes in the app SDK's route table (`imbue.app_sdk.api_schema`), every model in the library's `data_types.py` so the CLI's JSON and the API's JSON are the same shapes:

| Route                                  | Answers                                                                                                                                                                                                                                                                                                                                              |
| -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/routines`                    | `RoutineListing`.                                                                                                                                                                                                                                                                                                                                    |
| `GET /api/routines/<id>`               | `RoutineDetail` with recent runs.                                                                                                                                                                                                                                                                                                                    |
| `GET /api/routines/<id>/runs/<run_id>` | `RunDetail` with the log tail; `GET .../runs/<run_id>/log` the whole log as text.                                                                                                                                                                                                                                                                    |
| `POST /api/routines/<id>/run`          | Starts a manual run; 409 while one is in flight or routines are paused for an update, 400 for a broken definition.                                                                                                                                                                                                                                   |
| `PUT /api/routines/<id>/enabled`       | `{"is_enabled": bool}`.                                                                                                                                                                                                                                                                                                                              |
| `PUT /api/routines/<id>/schedule`      | The schedule fields; 400 with the validation message. For a routine an app owns the schedule is kept in its state (section 4.1).                                                                                                                                                                                                                     |
| `DELETE /api/routines/<id>/schedule`   | No body. Goes back to the schedule the routine's app gives it, by rescheduling it to its definition's own schedule, which clears the override (section 4.1); answers the `RoutineRow`, the same when there was no override to drop. 409 for a routine no app owns, 400 for one whose definition does not load, 404 for an id there is no routine of. |
| `POST /api/routines/<id>/fix`          | Opens the fix chat; answers its id.                                                                                                                                                                                                                                                                                                                  |
| `DELETE /api/routines/<id>`            | Removes the routine; 409 while a run of it is in flight, and for a routine an app owns.                                                                                                                                                                                                                                                              |
| `GET /api/health`, `GET /api/schema`   | As every app.                                                                                                                                                                                                                                                                                                                                        |

A preview boot (`ROUTINES_APP_PREVIEW`) answers every mutation with 403, as the shell's preview does.

Every mutation goes through the library, which is what the CLI runs, so the app and an agent cannot disagree.
The page polls the listing every 30 seconds, every 5 while a run is in flight, and never while a dialog is open.

## 11. Built-in routines and the Caretaker

The template ships one definition, `system/routines/caretaker.toml`:

```toml
title = "Nightly check-up"
what = "Checks the workspace each night, and opens a chat only when something needs attention."
every = "1d"
at = "02:00"
command = ["uv", "run", "--no-sync", "caretaker", "check"]
enabled = true
timeout = "12h"
```

The check (`system/services/caretaker/`, whose README has its rules) reads five kinds of finding, one of them through the routines library: every other routine whose health is failing, overdue, broken, or waiting on the user at the time of the check, or whose command runs keep succeeding while their logs report failures (read through `app_error_scan`).
It also reads which creations no harden pass has covered (`app-manifest harden-status`), and keeps the routine's `at` at the start of the workspace's quiet hours, in the routine's state (`keep_schedule_in_state`) rather than in its file.
When there is something for the agent to do it wakes the chat as `routines wake caretaker` does, so the agent's chat is the run's chat (the wake takes the routine from the run's environment) and the run ends when the agent's turn does; an agent waiting on a harden worker keeps the run open, which the timeout allows for.
The agent reports its run failed (`routines report-failure`, 6.4) only when it could not do what the briefing asked for a reason in its own tools (the briefing unreadable, its records unwritable); a repair it could not make is an outcome it records in its own state, not a failed run. A failed wake fails the check, which puts the night's decision back when the chat recorded nothing, so the next night decides it again.
The runs it starts to reproduce or verify a repair (`routines run <id> --wait`) are recorded as its chat's.
The `caretaker` create template goes; the role it carried moves into the `caretaker` skill's opening, and the agent is created from the `automation` template like every other.
The `enable-caretaker` and `disable-caretaker` skills go; the Routines app's switch and `routines enable caretaker` are the switch.
The Caretaker's own state stays under `data/.state/caretaker/`, untouched by the switch, as before.

## 12. Migration and compatibility

`routines migrate-cron` converts what a workspace has:

- Every `data/.state/cron.d` entry whose line runs `run_job.sh` becomes a definition: the job id, `--every`, `--at`, and `--retry-after` map to the fields; a command that is `run_automation.sh <skill>` becomes `skill`; a `caretaker` entry becomes the switch on the shipped definition.
  `data/.state/jobs/<id>/` becomes the state's `last_succeeded_at` and `consecutive_failures`; a job that never ran on minds-v0.8.7 still keeps it under `system/data/.state/jobs/<id>/`, and when both hold one, the later success wins.
  The title is the id with the hyphens read as spaces, and `what` is the command, until an agent describes it.
- A plain cron line whose five fields are one of the shapes section 5 expresses becomes a definition the same way; one that is not is left in place with a warning in the boot log, since the daemon still runs it.
- A command is its words when the shell would only split it; one with quoting, operators or expansions runs through the entry's `SHELL` (else `/bin/sh`) as the text cron ran.
  `\%` is a literal `%`; a line whose bare `%` feeds the command input is left in place.
- Both copies of every converted entry are removed.
- The update dispatcher's `update-self-dispatch` entry stays with cron, untouched: the bootstrap writes it at every boot, and the shell's update routes (and an Imbue Studio app from before them) rewrite it whenever an update is armed, so a routine of it would run beside the cron line rather than replace it.

The bootstrap runs it at every boot, after the first-boot commit and before writing the tick entry; it is a no-op once nothing is left, and the recovery guard is never touched.
The definitions it writes are committed as every definition write is (section 4), one commit per definition; a commit the index refuses leaves the file written and the entry converted, as for any write.

`system/libs/automations` goes once the migration ships; `run_job.sh`'s tests become the library's.
`CLEANUP:` marks the migration and the legacy readers for removal once every workspace has booted a build that has them.

## 13. Documents, skills, and instructions

- A `manage-routines` skill replaces `manage-scheduled-tasks`, `enable-caretaker`, and `disable-caretaker`: when to make something a routine, the `routines add` forms, how to describe one, and the timezone check it keeps.
- `build-app` and `update-app`: periodic work in an app is a routine with `app = <name>`, never a loop or a thread inside the service; the comment the scaffold writes above `stop_when_no_windows` in the new app's `app.toml` says so.
- `AGENTS.md`: the "Apps and services" paragraph names routines and the skill; the vocabulary paragraph says an automation is a skill routine.
- `system/apps/README.md`, `system/libs/README.md`, `docs/system/workspace-internals.md`, `system/services/caretaker/README.md`, and the root README's creations list.
- The library's README is the reference for the file formats; this spec is the design.
- Changelog entries for every project touched.

## 14. Changes outside this repo

One, in the Imbue Studio app (`apps/minds` in the mngr repo): `AgentNotificationRequest` gains an optional `destination`, a workspace message `{"type": "minds:show-routine", "routine_id": "<id>"}` (the type lowercase `prefix:kebab-name`, every other field a string).
The feed entry carries it, and opening the entry raises the workspace and posts the message into its shell, which shows the page of the app whose manifest registers the type (the Routines manifest's `[[message_handlers]]` with `show = "/{routine_id}"`), rather than a chat; an entry from an agent that is not a chat (the services agent) and names no destination raises the workspace.
A desktop that does not know the field keeps today's behaviour, so the runner sends it unconditionally.
The runner sends the routine's title as the notification's `title`, which heads the entry when the sender is not a chat; the message is the body.
The desktop already registers every agent of a managed host with the gateway, the services agent included, so no grant changes.
That change is its own PR on the mngr repo and lands before the template's.

## 15. Testing

- `schedule_test.py`: every rule of 5.1 as a table, the month clamp, the weekday move, the retry floor, catch-up after a gap, `once` before and after success, and the described sentences by inline snapshot.
- `runner_test.py`: a command run over a real subprocess (a script that prints and exits as told): the log is streamed, the events are written, the state is updated, a timeout kills the process group, a held lock refuses a second run, a dead `current_run` is reaped as `interrupted`, `result.json` is read.
- `wake_test.py`: the skill run over a scripted chat app: each answer of the call as 6.4 maps it, a replaced run with the warning, a chat taken up and one that may not be, asking again until the deadline, blocked then succeeded, stopped is failed, timeout interrupts; `chat_app_test.py`: the chat app's routes over a fake HTTP server, and the lookup of a routine's earlier chat over a fake `uv` (which runs `mngr list`) on the PATH.
- `notifications_test.py`: the three rules over a fake gateway: one notification per streak, recovery, blocked once per run, and a dead gateway logged and ignored.
- `cli_test.py`: every subcommand over a temporary workspace root, `add` refusing a bad definition with the validator's message; `definitions_test.py`: an edit keeping a comment.
- `migrate_test.py`: the shapes of 12 and the one left in place.
- The app: `assert_api_schema_describes_app`, every route, and `vitest` over the views as Files does; the manifest in `system/test_app_manifests.py`'s built-in table.
- The bootstrap: the tick entry is rewritten every boot and can run from cron's own PATH, as the recovery guard's tests check.
- `system/libs/routines/test_routines.py`: a routine with `every = "1m"` in a temporary state dir runs through a real tick and shows up in `routines list`.
- Manual, on a workspace: add a routine from a chat, see it listed; run it now and watch the row turn to running and back; turn it off; turn on the Caretaker and see its introduction; break a routine and see the feed notification land on its page.

## 16. Implementation order

One commit per step, each leaving the tree green:

1. The library's definitions, schedule, state, and ledger with their tests.
2. The runner for command runs, the tick, and the bootstrap entry.
3. The skill run and `routines wake`.
4. Notifications.
5. The CLI.
6. The migration, the Caretaker definition, and the retirement of `system/libs/automations` and the two enabling skills.
7. The app's backend and API.
8. The app's frontend.
9. The skills and documents.

The minds change (section 14) can land at any point before step 4 ships to users.

## 17. Out of scope

- Routines that run while the workspace is stopped (the `mngr schedule` plugin on Modal is the path when it comes).
- Services with internal timers.
- Cron expressions and anything they express that section 5 does not.
- Running a routine's command somewhere other than the workspace.
- Cost per run; `mngr usage` already attributes a chat's spend, and the run page links the chat.
