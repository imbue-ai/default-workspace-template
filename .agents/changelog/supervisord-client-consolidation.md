The `check-app-errors` skill's scan is now a thin entry point over the `app_error_scan` library: its command, report and exit codes are unchanged.

The `build-app` scaffold's `--start` has supervisord pick up the new program over its control socket, and its "failed to become healthy" error shows the program's state from supervisord.
