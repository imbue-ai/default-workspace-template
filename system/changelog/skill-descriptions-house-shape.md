`AGENTS.md` no longer says when to use a skill whose description already says it, sends an agent to a shared reference only when the step needs what it holds, and a new test keeps those descriptions within what each harness shows its agent.

- `AGENTS.md` drops from 23,005 to 21,382 bytes: the lines that only named a skill and its trigger are cut (sharing, installing and updating an app, and which skill a GitHub request goes to, among them), and the triggers no description carried moved into the descriptions. That leaves a workspace about 2,600 bytes of its own additions before Antigravity stops reading the file.

- The four creation principles (default to a web view, preserve and surface raw data and its source, name things for what they do, a platform's internal APIs are valid) are stated in `AGENTS.md` again, since every build applies them.

- `playwright-fortress.md` is named for a launch that fails or a click or hover that lands wrong, not as reading before the first Playwright script; the executable path every script needs is in `AGENTS.md`. `web-frontend-testing.md` is named for running the chat app's or the shell's suite and for writing a browser test, not for running any browser test: every other app's suite runs whole.

- `AGENTS.md` states that checking an app in a chat turn is one `verify_app.py <name> --restart --marker "<text>"` call, and that `supervisorctl restart` on an app blocks for its 30 s `startsecs`.

- `system/test_skill_listing_size.py` (new) fails when the names and descriptions under `.agents/skills/` outgrow the listing a harness gives its agent: 30,000 characters on Claude Code and 10,000 tokens on Codex, less the room the harness's own and plugin skills take. Past that budget the harness cuts descriptions without saying so, and the agent stops finding those skills.
