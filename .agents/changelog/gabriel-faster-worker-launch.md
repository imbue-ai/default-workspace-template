Launching a worker (`create_worker.py launch`) is one `mngr create` where it was three mngr processes, each about two seconds to start in a workspace:

- It no longer lists the agents first to refuse a taken name. `mngr create` refuses one itself, before it creates anything, and `launch` turns that refusal into the same "already exists, destroy it or pick another name" message.

- The runtime dir, and a task's `source_artifacts_dir`, are copied into the worker's worktree by the create itself, before the agent starts, in place of a `mngr rsync` afterwards that started while the new agent was booting.

The skill scaffold writes a `pyproject.toml` that builds with uv's own build backend (`uv_build`), and every built-in skill and the shared scripts are converted to it, so a new checkout installs them without a build process each. `validate_skill.py` accepts either backend, so a skill built earlier with hatchling stays valid; `spec-summary.md` shows the new shape.

A worker's checkout no longer has every user-built app's environment synced for it. The harden guides for an app and a service, and `running-python.md`, say to run a user package's tests there with `uv run --locked pytest`, which fills its venv from its own lock.

`apps/verify.md` gains "From a worktree: a private instance": one call boots an app from the checkout an agent is working in, on a free port over a copy of its data, for a worker to check its own build. Its `curl` retry example named a fractional `--retry-delay`, which curl refuses; it now names whole seconds.

`apps/api-schema.md` gains a worked route: a parsed JSON body, a model answer under a non-default status, and the two kinds of refusal. A test runs it as written inside a scaffolded app.
