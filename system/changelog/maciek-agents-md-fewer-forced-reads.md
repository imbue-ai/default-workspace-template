`AGENTS.md` sends an agent to a shared reference only when the reference holds something the step needs:

- The four creation principles (default to a web view, preserve and surface raw data and its source, name things for what they do, a platform's internal APIs are valid) are stated in `AGENTS.md` itself, since every build applies them.

- `playwright-fortress.md` is named for a launch that fails or a click or hover that lands wrong, not as reading before the first Playwright script. The executable path, which every script needs, is in `AGENTS.md`.

- `web-frontend-testing.md` is named for running the chat app's or the shell's suite and for writing a browser test, not for running any browser test: every other app's suite runs whole.

- `AGENTS.md` states that checking an app in a chat turn is one `verify_app.py <name> --restart --marker "<text>"` call, and that `supervisorctl restart` on an app blocks for its 30 s `startsecs`.
