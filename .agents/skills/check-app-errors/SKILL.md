---
name: check-app-errors
description: Survey the health of the supervised apps and services on this host and find errors in their logs. Use after building or editing any app/service to confirm it is actually running cleanly, when something seems broken, or for a quick read on what (if anything) is currently failing.
metadata:
  author: imbue
---

# Checking apps for errors

Apps and services run under supervisord and log to
`/var/log/supervisor/<name>-stdout.log` and `<name>-stderr.log`. Routines are
not supervised programs: each run keeps its own log in the routines library.
One script surveys all of it; deciding what its findings mean is yours.

## Standing instructions

- The survey only looks. To restart a program after a fix, see the
  `update-app` skill:
  `uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart ...`
  for an app, `supervisorctl restart <name>` for a service with no port.
- The logs are container-local and **not** backed up: copy anything you need
  to keep somewhere else.

## Steps

1. Run the scan
2. Judge each finding
3. Summarize

## Step 1: Run the scan

```bash
uv run --no-sync .agents/skills/check-app-errors/python/check_app_errors_skill/scan_app_errors.py
```

It reports, in one call, the programs that are not `RUNNING`, the error and
soft-failure lines of every log (each distinct line once, with its count and
its first and last line numbers), the last lines of every log changed in the
last 24 hours, and the routines that need attention with their latest run's
log.

`--service <name>` narrows the error lines and tails to that program's logs,
for a check after you changed it. `--rotated` adds the rotated backups
(`<name>-stderr.log.1`, ...), for an error that is no longer in the live log.

Exit 0 means nothing was found, 1 that there are findings. Exit 3 means part of
the survey could not run; the end of the report says which part (supervisord
unreachable, the log directory unreadable, the routines unreadable). That is a
finding in itself, and the other parts' results above it still stand.

## Step 2: Judge each finding

- **A program not `RUNNING`.** `FATAL` or `BACKOFF`: it keeps crashing on
  start. `EXITED`: expected for a one-shot that finished (like
  `deferred-install`, exit status 0), a problem for a long-lived daemon.
  `STARTING` for minutes: it may be stuck.
- **An error line.** The line numbers tell stale from fresh: a group whose last
  line is near the log's total is happening now; one that stopped far above it
  is history. A traceback is found by its first line, and its last line names
  the actual exception, so read the context around the reported line
  (`tail -n 200 /var/log/supervisor/<name>-stderr.log`, or follow it live while
  you reproduce the problem with `supervisorctl tail -f <name> stderr`).
- **A soft failure** is a step that reports failing in prose, exits 0 and
  carries on. A pipeline that keeps its last good copy when a fetch fails is
  correct on its own, but it makes a dead integration look exactly like
  "nothing changed": a soft failure that is still repeating is a real problem.
- **A recent tail.** A word list cannot be complete, so read each tail and ask
  whether it describes success or a repeated failure. A program that is
  `RUNNING` may still be failing.
- **A routine.** The check is that its most recent run succeeded: a last log
  line describing the work done, not an error, and a time consistent with its
  schedule. `uv run --no-sync routines log <id>` is the whole log of its latest
  run; the `manage-routines` skill has the rest. One that has never worked is
  not "logging errors": the usual cause is the run's environment (a binary the
  wrapper's `PATH` cannot see, an env var the command inherited from an older
  workspace), so name the failing command verbatim. A routine that never
  starts at all is a problem of the tick that starts runs, whose log
  `/var/log/supervisor/routines-tick.log` says why.

## Step 3: Summarize

Report concisely, in plain terms:

- Which services are unhealthy (not `RUNNING`, or `RUNNING` but logging
  errors), which routines are not actually succeeding, and which of both are
  fine.
- For each problem: the error (the exception type and message), the exact log
  path and line, so a fix or a hand-off starts there rather than from a
  re-scan, and the likely cause if the trace makes it clear.
- Where you found nothing, so the reader knows the survey was thorough.
