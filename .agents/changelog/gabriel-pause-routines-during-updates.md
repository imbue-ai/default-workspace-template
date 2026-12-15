- update-self pauses the workspace's routines around the apply, before it stops the busy chats, and lets them run again after the chats are back, so the apply no longer cuts off a routine's run.

- manage-routines tells agents to write every routine run to be safe to run again, since retries, timeouts, restarts and the update's pause all rerun a run from the start. The detail is in its new `references/safe-to-run-again.md`, which also holds how a run reads what started it (`$ROUTINES_TRIGGER`).
