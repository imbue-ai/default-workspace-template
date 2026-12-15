The Screen spec (`docs/system/specs/screen/spec.md`) quotes the Screen's new stopped and setting-up wording: "The Screen was stopped." after Quit, "The Screen stopped unexpectedly." after a crash, a sentence saying the workspace ran low on memory after a memory shed, "The Screen couldn't start." when the stack did not come up, and "The Screen is still being set up in this workspace." or "The Screen couldn't be set up in this workspace." while it installs, and says that a refused Start is a toast rather than a line on the window.

`uv.lock` records the `testing` extra of `app-manifest` (pytest and playwright, for its shell stand-in test helpers) and the test suites that now list it: chat, the shell, Getting Started and the Screen.

`package-lock.json` records the Screen's frontend declaring `mithril`, which it now uses directly to draw the shared failure state and toasts.
