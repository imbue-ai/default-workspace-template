The root `pyproject.toml` names `system/libs/auth_sandbox` under `[tool.uv.workspace] exclude`: it is a built-in package with its own lock that only the sandbox image installs, so no workspace venv carries its `imbue-mngr-latchkey`.

- `user_packages.py` treats an excluded package as built-in, not a user package, and the root suite skips it.

- `set_mngr_pin.py` moves the library's mngr pin with the root's, and `--check` refuses a tree where the two differ.

- CI installs the pinned latchkey CLI and runs the library's suite from its own venv.

- The Screen's spec (`docs/system/specs/screen/spec.md`) describes its gate mode and sign-in mode.
