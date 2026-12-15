The shared frontend library reads every failed request one way and words it in one place, with the status and server text behind "See details" (see `system/libs/workspace_ui/changelog/gabriel-err-copy-w0-workspace-foundation.md`).

- The desktop-interface contract and the post-launch-paths plan say the shell writes no sentence of its own for a failed launch: it passes on the app's `detail` for any status, and the app's own `user_facing_message` and `routine` when the app sent them, and the frontend words the rest.

- The template pins mngr to a public export of the paired mngr branch, whose app SDK (`imbue.app_sdk`) gives `ErrorResponse` the optional `user_facing_message`, `routine` and `kind` fields and `error_response` the matching arguments, which `app_schema` re-exports. The workspace routes' description (`workspace_routes_api.json`) lists the three fields on every refusal.

- The design system's layer scale gains `toast` between `overlay` and `popover` (`docs/system/design-system.md`).

The desktop-interface contract documents `opensHelp` in the embedder's capabilities: "Report a bug" is offered only where the chrome says it opens its bug report, and the report carries the failure as `minds:open-help`'s `errorDetails` (embed contract v22). The app contract carries it to app pages: the handshake gains `canReportBug` (true only for a built-in app's page, sent again to every loaded page when it changes), and a page asks the shell for the bug report with the new `shell:report-bug {message, details}`.

The desktop-interface contract and the post-launch-paths plan document `askAgentToFix`, which gives every "Ask an agent to fix this" button one task through the new `shell:ask-agent {text, requestId, delivery?}`, answered with `shell:ask-agent-result`; the message the shell writes for every ask, led by `/assist` (the workspace's assist flow) and a sentence naming the app and window it was pressed in; the `text_param` a launch path with `app_params` may now declare; and Chat's `app-chat` launch path taking that message as its `message`, which an `app_chat` intake then sends to the chat about the app, else to the main chat. `shell:start-with-text` now carries a `requestId` too and is answered with `shell:start-with-text-result`.

The design guide (`docs/system/design-system.md`) has a section on buttons on failures and dark surfaces: on every failure surface the first button is primary and the rest secondary, none bare; on a dark surface they are the new `primary-inverse` and `secondary-inverse`; and every toast has a hairline edge so it stands off a dark surface. The workspace-themes plan lists the two new `data-variant` values of the button part.

The shared frontend library's send-refusal kinds gain the chat app's signed-out and deleted-chat cases (see `system/libs/workspace_ui/changelog/gabriel-err-copy-w1-chat.md`), for the chat app's plainer failure messages (see `system/apps/chat/changelog/gabriel-err-copy-w1-chat.md`).

The workspace shell's refusals say what failed in plain words, with a next step (see `system/apps/system_interface/changelog/gabriel-err-copy-w2-shell.md`).

- The desktop-interface contract describes the `user_facing_message`, `routine` and `kind` the shell's refusals carry (a deleted desktop among them), the launch route's `layout_saved` and `unsaved_kind`, the shortcut names the desktops carry on the wire and the `shortcut_names.json` beside the desktops file they come from, the startup read that is tried again until it answers, and the one boot notice (`data-boot-notice`) a page shows while either startup read goes unanswered.

The Screen spec (`docs/system/specs/screen/spec.md`) quotes the Screen's new stopped and setting-up wording: "The Screen was stopped." after Quit, "The Screen stopped unexpectedly." after a crash, a sentence saying the workspace ran low on memory after a memory shed, "The Screen couldn't start." when the stack did not come up, and "The Screen is still being set up in this workspace." or "The Screen couldn't be set up in this workspace." while it installs, and says that a refused Start is a toast rather than a line on the window.

`uv.lock` records the `testing` extra of `app-manifest` (pytest and playwright, for its shell stand-in test helpers) and the test suites that now list it: chat, the shell, Getting Started and the Screen.

`package-lock.json` records the Screen's frontend declaring `mithril`, which it now uses directly to draw the shared failure state and toasts.
