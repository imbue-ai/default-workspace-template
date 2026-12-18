`launch-task` counts a sub-worker in mngr's new `STARTING` state, one still being created, as live, so its lead is not idle while it is created.
