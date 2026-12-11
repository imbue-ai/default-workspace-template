`app-manifest` builds with uv's own build backend (`uv_build`) in place of hatchling, so a new checkout (a worker's worktree, an update's fresh environment) installs it without starting a build process for it.

`select-tests` prints `uv sync --locked --project <directory>` ahead of a user package's own lines: a worker's checkout now leaves a user package's venv empty, and that sync fills it from the package's own lock without ever rewriting the lock.

The import check of a package with no tests names the modules its `[tool.uv.build-backend] module-name` declares.
