The shell-file guard is now `system/test_apps_get_shell_files_from_the_shell.py` and covers every app, built-in ones included, plus the page kit (`workspace_theme.js`, `workspace_theme.css`) and HTML pages importing the files by their build path. Only the shell, `app_manifest`, code kept as it came and wrapped servers (apps with no Python project, which have no SDK to reach for) are exempt. Its failure message is shorter and points to `apps/code.md` for the setup.

The mngr pin moves to `13d539b636`, whose app SDK (0.2.0) serves the page kit beside the two modules.
