Chat titles and reply suggestions run `claude -p` and `codex exec` through the workspace's `ai_integration` library, in place of the chat's own copy of that code. They ask the same models in the same order, with the same thinking allowance, reasoning effort and timeouts, and a failure is logged as before. What changes:

- Neither CLI sees an ambient credential the chat's account does not own: `ANTHROPIC_AUTH_TOKEN` is now removed before `claude`, and `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN` and `MNGR_AGENT_STATE_DIR` before `codex`.

- The prompt is written while the CLI's output is read, so its length is not bounded by the pipe, and the timeout covers the whole call. Claude's instructions go in a private file (`--system-prompt-file`) rather than on its command line.

- Codex's answer is read from its `--json` events, so a failed run is reported with codex's own failure message.
