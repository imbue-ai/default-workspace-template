# Writing log messages

What an app, a service or a routine's command writes to its output is read by
people and by the workspace's error scan: the `check-app-errors` skill, and
the Caretaker's nightly check, which flags a routine whose successful runs
keep logging failures. The scan judges each line by its wording alone. Word
every line so that it says what happened and the scan reads it the same way:
a line that only looks like a failure sends an agent to repair something that
works, and a failure worded as anything else is never seen.

## A failure

- **A hard error** is a traceback, a logger's `ERROR`, `CRITICAL` or `FATAL`
  level, or a message that leads with `error:` (`error: gmail token expired`).
  Say what failed and why on the one line.
- **A failure the code carries on past** (it keeps its last good copy,
  skips one item) is a line with a failure word in it:
  `fetch failed: connection refused; keeping last copy`. Words the scan reads
  this way include `failed`, `failure`, `refused`, `timed out`,
  `permission denied`, `skipped` and `falling back`.
- A routine whose work failed still ends its run failed, as the
  `manage-routines` skill says. The log line is the evidence; the run's status
  is what the routine reports.

## Everything else

- **A line about something that worked has no failure word in it.** Write
  `synced 12 messages`, not `synced 12 messages, 0 failed`, and
  `left out 3 duplicates` or `3 already present`, not `skipped 3 duplicates`.
- **A count is a field and its value**: `name=N`, `name: N`, or JSON
  `"name": N`. The scan reads `failed`, `failure`, `refused`, `skipped` or
  `skipping`, or a field name built on one (`failures`, `failed_uploads`),
  followed by `=` or `:` and a lone `0` as a count of nothing, so
  `sent=3 failed=0` and `{"sent": 3, "failed": 0}` are not failures. Any other
  way of writing a zero (`0 failed`, `failed 0`, `no failures`, or a zero after
  another failure word, such as `timed out: 0`) reads as one.
- **An error field that holds nothing** is `error=None` or `"error": null`.
  `Errors: 0` and `Error=None` are fine too. Never write `error: none` or
  `error: 0`: either reads as a hard error.
- **These forms of an error word appear only in hard errors.** A line is a
  hard error wherever it has `Traceback`, `Exception`, `Error:`, `Fatal`, or
  upper-case `ERROR`, `CRITICAL` or `FATAL`; lower-case `error:`, `fatal:` or
  `critical:` (`sync error: retrying` is one); or lower-case `error`, `fatal`
  or `critical` at the start of a message or after a timestamp, or as
  `[error]` or `level=error`. Use them for nothing else.
