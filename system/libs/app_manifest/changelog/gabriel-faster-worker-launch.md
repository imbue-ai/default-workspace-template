`app-manifest` builds with uv's own build backend (`uv_build`) in place of hatchling, so a new checkout (a worker's worktree, an update's fresh environment) installs it without starting a build process for it.

`select-tests` prints a user package's own lines as `uv run --locked` in place of `uv run --no-sync`: a worker's checkout now leaves a user package's venv empty, and `--locked` fills it from the package's own lock without ever rewriting that lock.

The import check of a package with no tests names the modules its `[tool.uv.build-backend] module-name` declares.
