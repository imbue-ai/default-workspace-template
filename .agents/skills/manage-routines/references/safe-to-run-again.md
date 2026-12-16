# Writing a run that is safe to run again

Why a routine's run may run twice, what to record so the second run does no
harm, and what a run is told about how it started.

## Record what the run has done

A run can stop partway and run again from the start: a failed attempt is
retried after `retry_after`, a run past its timeout is stopped, a restart cuts
off whatever was running, and while the workspace's update applies routines
are paused (no run starts, and Run now is refused) and a run in flight is
stopped and run again once the update is done. So write a command, or a
routine's skill, so that a second run after a partial one does no harm: keep a
record of what it has already done that matters (sent, posted, charged,
written) in the routine's own state (a file under `data/.skills/<name>/` or
the app's `data/.apps/<name>/`), and check it before doing that again.

## A run that takes over one the update's pause stopped

A run that takes over one the update's pause stopped has the stopped run's id
in `$ROUTINES_RESUMES_RUN_ID` (empty otherwise), so a command that keeps its
own progress can pick up where that run was. A skill routine needs nothing:
its chat was paused with the rest of the workspace's chats and carries on
after the update, and the new run waits on that turn instead of starting
another.

## What started the run

`$ROUTINES_TRIGGER` says what started a command's run: `scheduled` or
`manual` (Run now in the app, or `routines run`), so a job can behave
differently when the user runs it by hand. A skill run finds the same in
`uv run --no-sync routines runs <id> --limit 1 --format json`, whose newest
record is its own run (`outcome` null, `trigger` `SCHEDULED` or `MANUAL`).
