# supervisord_client

The workspace's one client for supervisord's control socket
(`/var/run/supervisor.sock`, or the one `MINDS_SUPERVISOR_SOCKET` names), spoken
over XML-RPC as `supervisorctl` does, without starting a `supervisorctl`
process. `supervisord_client.rpc` has:

- `all_process_info` and `process_info`: every program's state, or one
  program's, as supervisord reports it (name, group, statename, start, stop,
  now, exitstatus, spawnerr, pid, ...); `supervised_pids`: the pid of each
  running program, empty when supervisord cannot be asked.
- `start_program` and `stop_program`, with or without waiting. A start of a
  program already started and a stop of one not running succeed.
- `restart_program`: stops a program supervisord counts as running
  (`needs_stop`), waiting for it to exit, then starts it. With
  `wait_for_start` the start waits out `startsecs` and a program that dies
  first is a fault, as with `supervisorctl restart`; without it the caller
  reads readiness from the program itself.
- `tail_stderr_log`: the end of a program's stderr log, up to a given length.
- `update_programs`: applies the program files as they are now, as
  `supervisorctl reread` and `update` do, and returns the groups it added,
  changed and removed, and any gone group it could not stop (left running).
- `supervisor_socket_path`, the socket to ask, supervisord's fault codes
  the calls tolerate (`ALREADY_STARTED_FAULT`, `NOT_RUNNING_FAULT`), and
  `FAILED_FAULT`, the status a group's stop reports for a program it could not
  stop, on which `update_programs` leaves that group in place.

A call raises `SupervisorUnreachableError` (an `OSError`) when supervisord
cannot be asked, and `SupervisorFaultError`, with supervisord's fault code and
string, when it refuses; both are `SupervisorError`s and name the RPC method
that failed. Each call takes a timeout, 2 s by default; a call that waits for a
program to stop or start needs a longer one, or none.
`supervisord_client.testing.fake_supervisord` serves chosen methods on a tmp
socket for tests, and `refused_supervisord` is a socket nobody listens on.

## Consumers

- `oom_priority`: the resource sampler and the workspace memory command read
  the running programs' pids.
- The System Monitor app: its pids, and quitting one of the user's apps.
- The shell (`system_interface`): app liveness, and starting and stopping an
  app's program.
- `system/scripts/workspace_scripts/verify_app.py --restart`.
- `app_error_scan` (the `check-app-errors` skill's scan): the programs that are
  not running.
- `app_install`: picking up an app's program files, and restarting its
  programs after an update.
- The `build-app` scaffold's `--start`.
- The Screen: starting, stopping and reading its stack's programs.
- The bug-report collector (`collect_bug_report_diagnostics.py`), under a
  bare `python3`: the services status in a report's metadata.

The memory guard's programs and the bug-report collector import this package
under a bare `python3` (no virtualenv), via an explicit `sys.path` entry, which
is why it is **stdlib-only** and must stay that way.
