# Repairing what the check found

Each of the briefing's `problems` has a `key` and a `kind`. Work through them
one at a time: look into the cause, put it right, check that it is right, and
record the outcome before the next one. The `weekly_note` entries come last.

## Contents

- Recording an outcome
- A routine that needs attention
- An update that did not go through
- A service in a bad state
- The chat app cannot list the agents
- A nearly full disk
- Processes left running
- Finished processes nothing collected
- The weekly note
- What a repair may not do

## Recording an outcome

Every problem you work on ends in one of two records:

```bash
uv run --no-sync caretaker finding <key> resolved
uv run --no-sync caretaker finding <key> failed
```

A third, `dismissed`, is for a problem the user explained or said to leave:
`references/memory.md` ("When the user explains or waves off a problem") has it.

- `resolved`: you put it right and checked. If it is still there tomorrow, the
  check wakes you again.
- `failed`: you could not put it right, or it is the user's to decide. It goes
  in your summary once, and the check stays quiet about it until it changes
  or the user asks.

A repair that changed code is committed, in a commit that says what was wrong.
A defect in built-in code (the `assist` skill's "Classify the cause" has the
test) is not fixed here: escalate it as
`.agents/shared/references/report-built-in-issues.md` says, record the problem
as `failed`, and say in the summary that it is reported.

## A routine that needs attention

Kind `ROUTINE`, key `routine:<id>`. Start from the brief the Routines app's
"Fix it" button builds, which has the routine's state, its recent runs and
its last output:

```bash
uv run --no-sync routines fix-brief <id>
```

Do what the brief asks, yourself: reproduce the failure (`uv run --no-sync
routines run <id> --wait`), track down the real cause and fix it, then run it
once more to see it succeed. Repair it the night it turns up; do not wait to
see whether it fails again.

When the cause is something only the user can do (an expired or missing
connection, a sign-in, a choice the routine is waiting on), it is `failed`:
say plainly in the summary what they need to do.

A routine found with fingerprint `SUCCEEDS_WITH_FAILURES` keeps reporting
success while its log says the work failed, run after run; the finding quotes
those lines and names the run's log. Repair it the same way, and check
afterwards that a run both succeeds and leaves no such lines. A command that
is right to carry on past the failure must still end its run as failed, not
as a success: exiting non-zero once it is done does that.

## An update that did not go through

Kind `UPDATE`. The check waited for the night's update before it woke you, so
none is running beside you unless the briefing's `update` says one still is.
Read what the update left before you change anything: the files under
`data/.state/update-apply/` (`run.json` for the run and its verdict,
`schedule.json` for the armed update and why its window passed,
`last-start.json` for a start's outcome and detail, `dispatcher.log` for what
the dispatcher did each minute), and the update's own chat when the problem
names one. Never edit those files and never run the `update-self` skill in
this chat: the update keeps its own record, which Imbue Studio reads, and is
started only with `caretaker start-update` (below), which starts it in the
Updates chat, never in this one.

When the cause is the user's to deal with, record the problem `failed` and say
in the summary what they need to do, and that updates cannot go ahead until
they do:

- `update:run`, `WAITING` or `NEEDS_DECISION`: the update is waiting for the
  user's answer in its own chat. Say what it is asking, from its hold detail
  or the verdict's.
- `update:schedule`, `NEEDS_SIGN_IN`: no AI account is signed in.
- `update:schedule` or `update:start`, `CHAT_BUSY`: someone was talking in
  the Updates chat, so the update could not start there. Never interrupt that
  chat: say the update starts once it is free.

Otherwise find the cause and fix what is the workspace's own:

- `update:schedule`, `LEASE_HELD`: an `updating workspace` lease held the
  update back. The dispatcher counts it only while its holder is still there,
  and an update pass holds it across turns, so close it only as
  `references/tickets.md` says for that lease: when its holder is `GONE` or
  `ARCHIVED`. A holder still there is an update of its own in flight: leave
  the lease, record the problem `failed`, and say in the summary which chat
  is updating the workspace.
- `update:schedule`, `NOT_STARTED` or `WINDOW_CLOSED`, or `update:dispatcher`,
  `NO_CRON_LINE`: the dispatcher did not run, or stopped running before the
  window closed. A missing line is written back by
  `python3 system/scripts/install_update_dispatcher_cron.py /etc/cron.d` from
  the workspace root; a cron daemon that is not running is restarted as a
  service is.
- `update:start` (`CREATE_FAILED`, `CHAT_APP_UNREACHABLE`), `update:schedule`
  (`DISPATCH_FAILED`), `update:run` (`STALLED`): the update's chat was never
  made or went away. The detail says why; a chat app that is down is repaired
  as a service is.
- `update:start`, `ALREADY_RUNNING` or `NO_ANSWER`: another start was already
  on its way, or this one got no answer, so the update may have started
  anyway. A run in `run.json` that began after the attempt in
  `last-start.json` means it did: record the problem `resolved`. Otherwise
  start it again as below; after `NO_ANSWER` the next start repeats the call.
- `update:run`, `STUCK`, `REFUSED` or `NEEDS_RECREATION`: the run ended
  without updating. Read its verdict detail and its chat for the cause.
- `update:channel`: the workspace has not read which version is current for a
  day. A fault in the address or the network setup is built-in: escalate it.
- `update:run`, `STILL_RUNNING`: leave the update alone; it is the update's
  own work. Record it `failed` and say how long it has been going.

Once the cause is fixed, start the update again, the way the user's update
button does:

```bash
uv run --no-sync caretaker start-update
```

It starts it only in a workspace that updates itself or has an update
scheduled, and exits 0 once the update's chat is made. Start one after a run
that ended `STUCK`, `REFUSED` or `NEEDS_RECREATION` only when you found and
fixed a cause you can name; without one, starting it again would fail the
same way. An update you start is the update's own from then on: record the
problem `resolved`, do not wait for it, and start no harden pass beside it
(`caretaker next-pass` refuses while it runs). Say in the summary what was
wrong and that the update is under way.

When it exits non-zero, the update did not start. The JSON it prints names
why: the `attempt`'s `outcome` when it has one, else its own. Handle that code
as the lists above say: one that is the user's to deal with is recorded
`failed` with what they need to do. Start it at most once more tonight; when
that start fails too, record the problem `failed` and say in the summary that
the update could not be started, and why.

## A service in a bad state

Kind `SERVICE`, key `service:<program>`: supervisord gave up on the program
(`FATAL`), keeps restarting it (`BACKOFF`), or saw it exit with a status its
program file does not allow (`EXITED`). Use the `check-app-errors` skill to
read why (`--service <program>` narrows its log lines to that program's logs).
Then:

- An app: restart and check it in one call, `uv run --no-sync
  system/scripts/workspace_scripts/verify_app.py <name> --restart`. Never
  `supervisorctl restart` an app by hand.
- Any other program: `supervisorctl restart <program>`, then `supervisorctl
  status <program>` once it has had time to settle.

A program that comes back and stays up after a restart is resolved. One that
crashes again has a cause to fix: fix it when it is in something the
workspace built, and restart once more.

## The chat app cannot list the agents

Kind `AGENT_LISTING`, key `chat-app:agent-listing`: the chat app's program is
up, but `GET /api/agents?tracked=true` did not answer with the agents, so the
check fell back on `mngr list` to say who is at work. Its summary says why.
Use the `check-app-errors` skill (`--service chat`) to read the chat app's
logs. A `503` in the summary means it has not read its agent list from mngr
yet: look again in a few minutes. Otherwise restart and
check it in one call, `uv run --no-sync
system/scripts/workspace_scripts/verify_app.py chat --restart`. The chat app is
built in: a cause in its code goes into the pending report with `caretaker
report add`, as `references/tickets.md` says for a built-in defect, and is
never fixed here.

## A nearly full disk

Kind `DISK`, key `disk`: the space the workspace can still write is at or
below the level the resource gauge warns at, and the summary names both. Work
out what is using the space (`uv run --no-sync disk-headroom`, then `du` over
the largest directories) and say it in the summary, largest first, in the
user's terms ("the recordings your meeting app keeps"). When the workspace's
own files are a small part of what is used, the disk is shared with whatever
else the machine holds (a workspace in a container on the user's computer):
say so, instead of suggesting they free their own files. Give the space left
in GB and the level, and say they can change the level, or turn the warning
off, by right-clicking the resource gauge in the taskbar and choosing
"Resource gauge settings...".
**Delete nothing**, however safe it looks. Record it as `failed`: it
is the user's to decide, and the check tells you again when the disk gets
critically short of space.

## Processes left running

Kind `LEFTOVER_PROCESSES`, key `processes:leftover`: processes still running
after what started them is gone, handed to the container's first process.
Before the check woke you, it already cleaned up the chats and workers that
were stopped to free memory or whose process ended by itself, which ends what
they left; what is listed is beyond that. Look at each with
`python3 system/services/oom_priority/bin/workspace_memory.py show <pid>`, which
says how much memory it holds, and its command line. One that names an agent
that is stopped or gone outlived it; one that names none is something a
command started in the background and nothing ended.

Ending a process cannot be undone, so do not end any of these yourself. Say
in the summary what each is, in the user's terms, and how much memory it
holds, ask whether to end them, and record the problem `failed`. When they
say yes, end each with `kill <pid>`, then `kill -9 <pid>` for one still there
a few seconds later.

## Finished processes nothing collected

Kind `ZOMBIE_PROCESSES`, key `processes:zombies`: processes that exited but
whose parent never collected them. Nothing can end one: only its parent can
collect it, or the parent's own exit hands it to the container's first
process, which does. They hold no memory, but the memory guard can keep
picking one, freeing nothing each time. The summary names each zombie's
parent; `python3 system/services/oom_priority/bin/workspace_memory.py show
<parent pid>` says what it belongs to. Restarting the parent is the fix, an
app or service as "A service in a bad state" says. A restart interrupts what
the parent is doing, so ask in the
summary first, record the problem `failed`, and restart it when the user says
yes. A parent that is a built-in program is a defect in it: report it as a
built-in defect is reported. A zombie whose parent is the container's first
process is on its way out: leave it, and record the problem `resolved` if it
is gone by the time you look.

## The weekly note

The briefing's `weekly_note` holds what the check gathered over the week
without waking you for it: hard errors in the service logs, and processes the
memory guard had to stop. There is nothing to record for these.

- Errors in the logs: the finding names the logs and quotes their newest
  errors; scan those logs with the `check-app-errors` skill for the rest.
  Errors that show a service is failing now are repaired as a service is,
  above. For the rest, work out what kept going wrong, per service.
- Processes stopped for memory: read the newest entries of
  `data/.state/oom_priority/events/shed.jsonl` for what was stopped and when:
  a `process_shed` line is the memory guard's, a `memory_stop` line a chat or
  worker someone stopped on purpose to free memory. Work out which of the
  user's things the guard had to stop, and how often. The
  `free-workspace-memory` skill says what can be done about it; anything that
  stops something of the user's is theirs to decide.

Most weeks the gathered output is ordinary noise, and little of it reaches
the summary (`summary.md`):

- What needs the user (a choice about what the memory guard keeps stopping, a
  fix that is theirs to decide) goes under "Needs you".
- Something of theirs that kept failing or was stopped, in a way they would
  have noticed, is one line under "Overnight", in plain terms.
- What recovered by itself (a brief limit hit, a switch to their other AI
  account, a dropped connection that came back) stays out.

When the note was the only reason you were woken and none of it reaches the
summary, there is no news: send no notification, and make the summary a
single line saying the week's checks turned up nothing that needs them.

## What a repair may not do

- Delete the user's files, data, records or apps.
- Do something that cannot be undone (send something, spend money, drop
  stored data): ask in the summary, record the problem as `failed`, and do it
  when they say yes.
- Change how something the user built behaves beyond making it work again.
  A fix that needs a choice of theirs is described in the summary and left
  for them.
