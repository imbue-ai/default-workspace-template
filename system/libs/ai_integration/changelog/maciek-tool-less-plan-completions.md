`complete()` on a ChatGPT plan is tool-less: `codex exec` runs with its shell, file edits, images, web search and the ChatGPT account's connectors and plugins switched off, and `system` replaces codex's own instructions instead of leading the prompt. The call fails if a codex release no longer knows one of the switches.

`complete()` on a Claude sign-in loads no MCP server: `--tools ""` removes only claude's built-in tools, and a claude.ai sign-in also brings the account's connectors (mail, drive, calendar) as tools a headless run could call.
