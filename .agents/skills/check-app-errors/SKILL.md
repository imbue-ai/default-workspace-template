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

It reports the programs that are not `RUNNING`, the error lines of every log,
the last lines of every log changed in the last day (newest first: a
crash usually just wrote to the top one), and the routines that need attention
with how many of their recent runs succeeded and the end of their last finished
run's log (the run in flight's when it waits on the user or none has finished).
A command routine still scheduled (not switched off, nor a one-time routine
that is done) whose latest finished run succeeded while its log reports errors
or failures, as most of its recent successes did, is listed too, with those
lines.

`--service <name>` narrows the error lines and tails to one program's logs,
after you changed it; the name `supervisorctl status` prints works, and an
app's sidecar programs (`<app>-<role>`) are separate names. The services and
routines are still surveyed whole, so read the exit code with that in mind.
`--rotated` adds the rotated backups (`<name>-stderr.log.1`, ...), for an error
that is no longer in the live log.

Exit 0: nothing found. Exit 1: findings. Exit 3 (which wins over 1): part of
the survey could not run, and the end of the report says which (supervisord
unreachable, a program file unreadable, the log directory or one log
unreadable, no log under the `--service` name given, the routines
unreadable). The other parts' results above it still stand. A wrong
`--service` name is a typo to fix; anything else there is a finding in itself.

## Step 2: Judge each finding

- **A program not `RUNNING`.** One marked `(expected: ...)` never started
  (`autostart=false`, such as the screen programs), was stopped on request, or
  exited with a status its conf's `exitcodes` allows (0 when it names none;
  the one-shot `env-converge` allows 0 or 3); it is not a finding. Stopped on request is
  normal for an app: the shell stops one whose windows all closed and starts it
  again on the next visit, and the screen programs stop when the screen ends.
  It is worth a look only for a background service that should be running.
  Otherwise: `FATAL` or `BACKOFF`, it keeps crashing on start; `EXITED`, a
  daemon that died; `STARTING` for minutes, it may be stuck.
- **An error line.** Lines that differ only in a leading timestamp are one
  entry, shown as the newest of them, so its timestamp says whether it is
  happening now; a log missing from the recent tails has been quiet for a day,
  and a rotated backup is older than its live log; a repeated entry also says
  when it first appeared. Error lines match `Traceback`, `Exception`, `ERROR`,
  `Error:` (so not `Errors: 0`, `Error=None` or `Error retrieving`),
  `CRITICAL`, `FATAL` or `Fatal` anywhere, and lower-case `error`, `fatal`
  or `critical` where it names a level or leads a message (`error:`,
  `[error]`, `level=error`); soft lines match failure words such as `failed`,
  `permission denied` and `falling back`, in any case, but not `failed`,
  `failure`, `refused`, `skipped` or `skipping` as a zero count such as
  `"failed": 0` or `failed=0`. A line in the user's own app, service or
  routine that only looks like a failure is fixed in its wording; before you
  reword it, read `.agents/shared/references/log-messages.md`.
  A traceback is one entry at its first line, named by the exception that
  ends it; read the frames above that exception with
  `sed -n '<line>,+40p' <log>`, the end of a log with
  `tail -n 200 /var/log/supervisor/<name>-stderr.log`, or follow it live
  while you reproduce the problem with `supervisorctl tail -f <name> stderr`.
- **More lines than the report shows.** Each kind is capped per log ("N more
  distinct matching lines not shown"), followed by the `grep` commands that
  list every matching line of that log.
- **A soft failure** is a step that reports failing in prose, exits 0 and
  carries on. A pipeline that keeps its last good copy when a fetch fails is
  correct on its own, but it makes a dead integration look exactly like
  "nothing changed": a soft failure that is still repeating is a real problem.
- **How often it fails.** Count, do not skim: set an entry's count against the
  runs that worked. For a log, count its success lines with `grep -c '<a line
  a good run prints>' <log>`; for a routine, the report says how many of its
  recent runs succeeded. A few failures among many successes are normal (the
  network dropped, the laptop was asleep). A job that has failed on every run
  since the log began (the entry first appeared near the log's start, and no
  success line follows it) is broken, not flaky, and so is a scheduled job with
  no recent sign of success.
- **A job that succeeds without doing its work.** A routine listed with "its
  latest finished run succeeded, but its log reports failures" exits 0 while
  its work fails, which the status alone never shows. A routine whose health
  is otherwise fine is listed for it only when most of its recent successes
  logged failures too; one listed for its health (Overdue, say) shows the
  line for its latest run alone. Either way the report counts how many
  successes logged failures. A `RUNNING` service whose every cycle logs a
  failure is the same. Judge from the lines whether the work got done: one
  that never does is a problem, named by the line that says why.
- **A recent tail.** A word list cannot be complete, so read each tail and ask
  whether it describes success or a repeated failure. A program that is
  `RUNNING` may still be failing.
- **A routine.** Needs you means a run is waiting on the user's answer: tell
  them, it is not a failure. Broken means its definition does not validate;
  the detail line says why. For Failing and Overdue the check is that its most
  recent run succeeded: a last log line describing the work done, not an
  error, and a time consistent with the schedule `uv run --no-sync routines
  list` shows. The report prints the end of that run's log and the
  `routines log` command for more of it; the `manage-routines` skill has the
  rest. One the report says has never worked (it has run, and no run ever
  succeeded) is not "logging errors": the usual cause is the run's environment
  (a binary the wrapper's `PATH` cannot see, an env var the command inherited
  from an older workspace), so name the failing command verbatim. A routine
  that never starts at all is a problem of the tick that starts runs, whose log
  `/var/log/supervisor/routines-tick.log` says why.

## Step 3: Summarize

Report concisely, in plain terms:

- Which services are unhealthy (not `RUNNING` when they should be, or `RUNNING`
  but logging errors), which routines are not actually succeeding (failing, or
  succeeding without doing their work), and which of both are fine.
- For each failure, how often: flaky (a few failures among successes) or
  broken (failing every time).
- For each problem: the error (the exception type and message), the exact log
  path and line, so a fix or a hand-off starts there rather than from a
  re-scan, and the likely cause if the trace makes it clear.
- Where you found nothing, so the reader knows the survey was thorough.
