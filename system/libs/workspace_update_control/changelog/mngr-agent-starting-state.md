The update dispatcher counts a lead or worker agent in mngr's new `STARTING` state, one still being created, as busy, so its watchdog counts no idle ticks while the agent is created.
