- `launch-task` counts a sub-worker in mngr's new `STARTING` state, one still being created, as live, so its lead is not idle while it is created.

- `update-self` never pauses an agent that is being created, for the apply or for memory, since a stop would break its create.

- The agent instructions that decide whether a sub-worker or a lease holder is live count `RUNNING_BACKGROUND` and `STARTING`, as the code does.
