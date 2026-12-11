`system-interface` builds with uv's own build backend (`uv_build`) in place of hatchling, so a new checkout (a worker's worktree, an update's fresh environment) installs it without starting a build process for it.

Its `pyproject.toml` no longer names `license-files`, which that backend refuses beside a license that is not an SPDX expression; the `LICENSE` file itself stays.
