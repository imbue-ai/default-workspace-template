Each harness's runner now lives in its harness's package, beside how it reports a failure, laid out like the chat app's `harnesses/` folders. Code that imported a runner module directly moves to the new path:

- `ai_integration.claude_p` is now `ai_integration.harnesses.claude.runner`

- `ai_integration.codex_exec` is now `ai_integration.harnesses.codex.runner`

- `ai_integration.pi_exec` is now `ai_integration.harnesses.pi_coding.runner`

- `ai_integration.agy_exec` is now `ai_integration.harnesses.antigravity.runner`

- `ai_integration.grok_exec` is now `ai_integration.harnesses.grok.runner`

- `run_in_own_process_group` and `end_process_group`, which the runners use, are now in `ai_integration.harnesses.process`

Every harness has a runner class (`ClaudeRunner`, `CodexRunner`, `PiRunner`, `AgyRunner`, `GrokRunner`) that answers a `HarnessCompletion` or `HarnessTask` with a `HarnessAnswer` (`ai_integration.harnesses.runner`), and `complete()` and `run_task()` run on them; the `ai_result_from_*` builders in `account_calls` are gone. `claude_p_task` accepts `model=None` for the account's default model. The dataclasses-import ratchet counts one fewer, since `account_calls` no longer imports `dataclasses`.
