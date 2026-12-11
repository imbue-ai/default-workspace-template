# Repairing what the check found

Each of the briefing's `problems` has a `key` and a `kind`. Work through them
one at a time: look into the cause, put it right, check that it is right, and
record the outcome before the next one. The `weekly_note` entries come last.

## Contents

- Recording an outcome
- A routine that needs attention
- A service in a bad state
- The chat app cannot list the agents
- A nearly full disk
- The weekly note
- What a repair may not do

## Recording an outcome

Every problem ends in one of two records:

```bash
uv run --no-sync caretaker finding <key> resolved
uv run --no-sync caretaker finding <key> failed
```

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
logs. A `503` that says the agent list is not known yet means it is still
reading its first one: look again in a few minutes. Otherwise restart and
check it in one call, `uv run --no-sync
system/scripts/workspace_scripts/verify_app.py chat --restart`. The chat app is
built in: a cause in its code goes into the pending report with `caretaker
report add`, as `references/tickets.md` says for a built-in defect, and is
never fixed here.

## A nearly full disk

Kind `DISK`, key `disk`. Work out what is using the space (`uv run --no-sync
disk-headroom`, then `du` over the largest directories) and say it in the
summary, largest first, in the user's terms ("the recordings your meeting app
keeps"). **Delete nothing**, however safe it looks. Record it as `failed`: it
is the user's to decide, and the check tells you again when the disk gets
fuller.

## The weekly note

The briefing's `weekly_note` holds what the check gathered over the week
without waking you for it: hard errors in the service logs, and processes the
memory guard had to stop. There is nothing to record for these.

- Errors in the logs: the finding names the logs and quotes their newest
  errors; scan those logs with the `check-app-errors` skill for the rest.
  Errors that show a service is failing now are repaired as a service is,
  above. The rest goes in the note as one line per service that says what
  kept going wrong, in plain terms.
- Processes stopped for memory: read the newest entries of
  `data/.state/oom_priority/events/shed.jsonl` for what was stopped and when.
  Say which of the user's things were stopped and how often. The
  `free-workspace-memory` skill says what can be done about it; anything that
  stops something of the user's is theirs to decide.

The note is one short paragraph of the summary, under words like "This week I
also noticed".

Most weeks the gathered output is ordinary noise. When the note was the only
reason you were woken and nothing in it is a real problem, there is no news:
send no notification, and make the summary a single line saying the week's
checks turned up nothing that needs them.

## What a repair may not do

- Delete the user's files, data, records or apps.
- Do something that cannot be undone (send something, spend money, drop
  stored data): ask in the summary, record the problem as `failed`, and do it
  when they say yes.
- Change how something the user built behaves beyond making it work again.
  A fix that needs a choice of theirs is described in the summary and left
  for them.
