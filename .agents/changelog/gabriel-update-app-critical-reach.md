`update-app`'s careful flow and update-self's critical-app leases no longer name libraries by hand. Each asks `app-manifest critical-reach`, which reads the critical apps and everything they run off the tree. Before, the prose listed five libraries, while the chat and the shell import about fifteen more at runtime (`workspace_profile`, `chat_background_tasks`, `supervisord_client`, `share_grants`, `workspace_update_control`, `disk_headroom`, `latchkey_access` and others), the shell imports `system/scripts` and the backup services, and the terminal imports `app_manifest`. A chat could edit any of them in the served tree and restart, breaking a critical app with no lease and no rollback.

- Routing: a change goes through the careful flow when `critical-reach` names any app for the paths it edits, a critical app's own supervisord program file included, whether it enters through `update-app` or `update-creation`.

- Hard rule: a path `critical-reach` names is never edited in the served tree.

- Heals: `heal-creation` runs `critical-reach` over the worker's fix before it merges. A fix that reaches a critical app, wherever the incident showed up, goes live through the update apply, which health-checks the critical apps and keeps a rollback point the shell offers back, instead of a plain merge into the served tree.

- Leases: the careful flow takes `editing critical app <name>` for each app `critical-reach` names. update-self's apply takes them for each app the target's `critical-reach` names over the update's diff, run from the worker's checkout, so a release that adds a critical app or a library is leased by what it adds, on a workspace whose own `app-manifest` predates the command. A change to a non-critical app's frontend (Getting Started, Files and the rest) no longer takes the shell's and the chat's leases: the apply's one build re-emits their bundles too, but from sources the change left alone, and the apply still health-checks every critical app.

- Freshness check: a pass is stale when `critical-reach`, judged by the worker's checkout, names an app the pass holds a lease on for what the served branch changed since it branched, besides the pass-scope and branch-diff checks.

The tests that held these passages to the libraries the frontends compile in are replaced by one that fails when a package path list comes back into them.
