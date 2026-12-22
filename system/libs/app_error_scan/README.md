# app_error_scan

Surveys what on this workspace needs attention, as typed results: the
supervised programs that are not running, the error lines in their logs, and
the routines whose health needs a look. The `check-app-errors` skill's
`scan_app_errors.py` prints a report from it; other system code (the
Caretaker's nightly check) builds its own findings from the same results
rather than parsing that report.

- `program_states.survey_programs(socket_path, expected_exit_codes)` asks
  supervisord (through `supervisord_client`) for every program and returns a
  `ProgramSurvey`: each program not `RUNNING` as a `ProgramProblem` (state,
  exit status, time in the state, spawn error) with the `ExpectedReason` its
  state is normal for it, if it is. A program that never started, was stopped
  on request, or exited with a status its `[program:]` section's `exitcodes`
  allows (`read_expected_exit_codes(conf_dir)`, 0 when it names none) is
  expected. `ProgramSurvey.unexpected_problems` are the findings.
- `log_scan.survey_logs(log_dir, is_rotated_included, program_name, now_epoch)`
  returns a `LogSurvey`: per log, the matching lines grouped as
  `ErrorLineGroup`s. A group is every occurrence of one line ignoring a leading
  timestamp, with its `kind` (`LineKind.ERROR` for the capitalized and
  upper-case error words anywhere, `Error` only as `Error:` (not `Errors: 0` or
  `Error retrieving`), and the lower-case ones as a level or a message's lead,
  `LineKind.SOFT` for failure prose in any case, but not `failed`, `failure`,
  `refused`, `skipped` or `skipping` naming a zero count such as `"failed": 0`
  or `failed=0`), its count, its first and last line numbers, the newest
  occurrence's text, and `first_written_at` and `newest_written_at`, the times
  their leading timestamps name. A Python traceback is one group named by the
  exception that ends it. Each kind keeps its newest 8 groups per log. It also
  reads the last lines of every log changed in the last day. Given the
  `positions` an earlier survey returned (`resume_from`), it scans each live
  log only from where that one stopped, unless the file was rotated or
  truncated since (`LogPosition` tells the files apart by device and inode);
  `scan_log_from` does the same for one log.
- `routine_health.survey_routines(service)` returns a `RoutineSurvey`: each
  routine that is Failing, Overdue, Broken or waiting on the user, and each
  command routine still scheduled whose latest run succeeded while its log has
  matching lines (`latest_success_failures`), as most of its recent successes'
  logs did, with its latest run's log lines and a `RunTally` of its recent runs
  (finished, succeeded, successes whose logs were read, and those of them with
  matching lines). `read_repeated_success_failures(service, row)` is that last
  check for one routine's `RoutineRow` (a row of `service.listing()`), which
  the Caretaker's nightly check also makes;
  `workspace_routines_service(environ, repo_root)` is the service over the
  workspace's routines.
- `survey.run_survey(...)` runs the three parts on their own and returns a
  `Survey`; a part that could not run is `None`, with a `SurveyFailure`
  naming the part and why. `has_findings` says whether any part found
  something.

A part that cannot run raises `SurveyPartError` when called on its own.
`testing.py` holds the helpers the tests here and the skill's tests share.
