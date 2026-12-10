The shared frontend library reads every failed request one way and words it in one place, with the status and server text behind "See details" (see `system/libs/workspace_ui/changelog/gabriel-err-copy-w0-workspace-foundation.md`).

- The desktop-interface contract and the post-launch-paths plan say the shell writes no sentence of its own for a failed launch: it passes on the app's `detail` for any status, and the app's own `user_facing_message` and `routine` when the app sent them, and the frontend words the rest.

- The template pins mngr to a public export of the paired mngr branch, whose app SDK (`imbue.app_sdk`) gives `ErrorResponse` the optional `user_facing_message`, `routine` and `kind` fields and `error_response` the matching arguments, which `app_schema` re-exports. The workspace routes' description (`workspace_routes_api.json`) lists the three fields on every refusal.

- The design system's layer scale gains `toast` between `overlay` and `popover` (`docs/system/design-system.md`).
