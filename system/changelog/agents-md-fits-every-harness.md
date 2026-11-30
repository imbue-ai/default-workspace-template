Every agent harness now reads the whole of `AGENTS.md`. Antigravity truncates any rule file past 24,000 bytes, with no setting to raise it, so on a 52,694-byte file it lost more than half of its standing instructions.

- `AGENTS.md` is rewritten from 52,694 to 23,978 bytes. The same instructions are stated in fewer words; text a skill or shared reference already says is cut (how an app's generated program file and record work, an app's two repositories, which words about GitHub mean which); and detail needed only at one step (designing a creation, answering a chat room, driving Fortress from Playwright, escalating a built-in defect, a command that fails) moves to a shared reference that `AGENTS.md` names at that step.

- `system/test_agents_md_size.py` (new) fails when `AGENTS.md` exceeds the smallest limit across the harnesses: Antigravity's fixed 24,000 bytes, or Codex's `project_doc_max_bytes` in `.mngr/settings.toml` if lower.

- `docs/system/app-icons.md` no longer lists `AGENTS.md` among the places that restate the icon rules.
