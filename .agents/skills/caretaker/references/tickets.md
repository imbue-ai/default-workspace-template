# Tidying what was left alone

Agents record what they could not finish as regular `tk` tickets, hold leases
while they work, and sometimes write up a report for Imbue they could not
send. Nobody reads these again. The briefing's `tickets_to_tidy` are open
tickets nobody has changed for a day, each with its `kind`, `holder` (the
agent working it), `creator` and, for a pass, its `worker_name`, and where the
holder and worker stand (`holder_standing`, `worker_standing`);
`reports_to_tidy` are report files left in flows' scratch folders. Each comes
up once; it comes up again only if it changes, so **leave a ticket you keep
open exactly as it is**: a note on it would bring it back tomorrow. A lease or
pass ticket you leave also comes back a week later, in case its holder or
worker has gone since.

## Contents

- Who is at work right now
- Leases and pass tickets
- Every other ticket
- Leftover report files
- Sending the report

## Who is at work right now

The check looked each holder and worker up in the chat app's agent listing,
or, when the chat app could not answer, in `mngr list` and the background-task
markers:

- **`BUSY`**: it will carry on by itself, with a turn in flight or a
  background task it is waiting on. Never touch a ticket whose holder is busy.
- **`IDLE`**: waiting on the user, or stopped without being archived.
- **`ARCHIVED`**: a worker stopped on purpose. A chat's agent that a handoff,
  or a new run of a routine's chat, retired is renamed, so its name finds the
  chat's new agent and stands as that agent does.
- **`GONE`**: no agent has that name.
- **`UNKNOWN`**: neither could list the agents, or mngr failed on some and
  left this one out. Treat it as busy; the ticket comes up again the next
  night.

## Leases and pass tickets

- **`EDITING_LEASE`** (`editing service <name>`, `editing critical app
  <name>`): held for one turn and released at its end, so a holder that is not
  busy left it behind. Close it:
  `tk close <id> "Left behind by <holder>, which is no longer editing; closed by the Caretaker."`
- **`PASS`** (`crystallize ...`, `update ...`, `heal ...`, `update-self`,
  `migrate-workspace`, `updating workspace`): held across turns while its worker runs,
  so an idle holder alone means nothing. When the worker is `BUSY`, `IDLE` or
  `UNKNOWN`, leave it. One `ARCHIVED` was stopped on purpose, by its
  lead after its pass failed
  (`.agents/shared/references/lead-proxy/worker-failure.md`) or by the user to
  free memory (the `free-workspace-memory` skill), and the ticket was left open
  for the user to resume: name it once in your summary as stopped and waiting
  on them. When the worker is `GONE` and the holder is
  not busy, close it, naming the branch the work may still be on:
  `tk close <id> "Its worker <worker_name> is gone; any work it did is on branch mngr/<worker_name>. Closed by the Caretaker."`
  With no `worker_name` (`updating workspace`), close it only when its holder
  is `GONE` or `ARCHIVED`.

## Every other ticket

Read it (`tk show <id>`) and decide what it is:

- **Something of the user's that is broken** (an app, service, skill or
  routine they have): fix it as a repair (`references/repairs.md`), commit it,
  then `tk close <id> "<what was wrong and what fixed it>"`.
- **Already resolved**: show it concretely (the test now passes, the error is
  gone from the logs, the file it names was fixed) before you close it with
  what showed it: `tk close <id> "Resolved: <evidence>"`. A guess is not
  evidence; leave the ticket instead. A defect in built-in code goes by its
  own item below, even when it is resolved.
- **A duplicate** of an older ticket about the same thing:
  `tk close <id> "Same as <older id>."`, leaving the older one as it is.
- **A defect in built-in code** (the `assist` skill's "Classify the cause"
  has the test). Never fix it here. When
  `.agents/shared/references/report-built-in-issues.md` ("Report only what
  imbue does not already have") leaves it out of a report, close it:
  `tk close <id> "Left out of the report: <what showed it is fixed, or where the test is marked flaky and that it passed when rerun>."`
  Otherwise check it was not already reported: the ticket's notes
  ("reported", "escalated", "report sent"), other tickets' notes, and
  `uv run --no-sync caretaker report show`. If it was, close it:
  `tk close <id> "Already reported to Imbue: <where that says so>."`
  Otherwise add it to the pending report and leave the ticket untouched:

  ```bash
  uv run --no-sync caretaker report add --title "<short title>" \
      --details "Root cause: <file:line and what is wrong>. Classification: built-in (<mngr / template / datalib / update-self>). Fix: <what would fix it>." \
      --ticket <id>
  ```

- **Something only the user can decide** (a feature they asked for later, a
  sign-in they declined): leave it, and name it once in your summary.

## Leftover report files

A report file is a flow's scratch, not the user's. Read it. Add each built-in
issue in it that was not already reported, and that
`report-built-in-issues.md` does not leave out, to the pending report with
`--file <path>` (and `--ticket` for a ticket it names). When nothing in it is
waiting (it says it was sent, or every issue in it is reported or left out),
remove it: `rm <path>`.

## Sending the report

Only when the user asks. Read the pending issues:

```bash
uv run --no-sync caretaker report show
```

An update may have fixed one since it was added, so check each again against
"Report only what imbue does not already have" in
`.agents/shared/references/report-built-in-issues.md`, and leave out what it
leaves out. Send the rest as one report, numbered, exactly as that file says:
it opens a pre-filled form in Imbue Studio for the user to review and submit.
When the call answers `{"ok": true}` (or when every issue was left out, with
nothing sent), record it, which empties the pending report and prints what it
held:

```bash
uv run --no-sync caretaker report sent
```

Then, for each issue it prints: on each of its tickets,
`tk add-note <id> "Reported to Imbue on $(date +%F) in the Caretaker's report."`
and `tk close <id> "Reported to Imbue."`, or for one you left out:
`tk close <id> "Left out of the report: <what showed it is fixed, or where the test is marked flaky and that it passed when rerun>."`
Remove each of its files. When a report went, tell the user the form is open
for them to review and submit, and name what it covers; when every issue was
left out, tell them nothing needed sending, and why.
