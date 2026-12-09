Detail that `AGENTS.md` no longer carries now lives where it is used:

- `creation-principles.md` (new): default to a web view, preserve and surface raw data and its source, name things for what they do, and use a platform's internal APIs. `build-app` step 1, `fetch-process-show` and `do-something-new` read it before shaping a creation, and `crystallize-creation` names its slug by it.

- `chat-rooms.md` (new): reading a chat room and answering there.

- `playwright-fortress.md` (new): launching Fortress from Playwright, waiting for its first-boot install, the sandbox flag, and driving controls around its cursor glide. `apps/verify.md` links it.

- `runtime-failures.md` (new): a command killed by memory pressure, a tool gVisor cannot run, a full `/tmp`, a `ModuleNotFoundError` from mngr, a spurious `test_no_type_errors` failure, and a commit that fails the first time.

- `report-built-in-issues.md` says when to report a built-in defect and when to submit a fix with `submit-upstream-changes`.

- `update-app` step 5 starts the change's test gate in the background, as `build-app` does, and step 3 says a changed app icon is built to `docs/system/app-icons.md`.

- `connect-external-service` takes the sign-in route (the endpoints a service's own website calls) when the documented API cannot do the task, not only when no key works.

- `web-frontend-testing.md` states the `real_claude` and `real_codex` marks, that the chat app skips those tests by default, and that naming a browser test file without `-m ''` or `-m browser` deselects it.

- `glossary.md` defines a template as a snapshot of a whole workspace, which another can be created from or adopt, with one app shared on its own instead.

- `publish-app` points at `github-sync`, not `AGENTS.md`, for which requests are a push or a backup rather than a publish.
