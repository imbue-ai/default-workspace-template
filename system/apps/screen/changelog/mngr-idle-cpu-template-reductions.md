While the Screen is stopped, its band sweep no longer asks supervisord every ten seconds for the session's pid; each ask started a `supervisorctl` process, about 0.02 of a core on an idle workspace.
