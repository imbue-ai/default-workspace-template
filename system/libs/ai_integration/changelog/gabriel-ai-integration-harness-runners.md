Each harness's runner now lives in its harness's package, beside how it reports a failure, laid out like the chat app's `harnesses/` folders. Code that imported a runner module directly moves to the new path:

- `ai_integration.claude_p` is now `ai_integration.harnesses.claude.runner`

- `ai_integration.codex_exec` is now `ai_integration.harnesses.codex.runner`

- `ai_integration.pi_exec` is now `ai_integration.harnesses.pi_coding.runner`

- `ai_integration.agy_exec` is now `ai_integration.harnesses.antigravity.runner`

- `run_in_own_process_group`, which every runner uses, is now in `ai_integration.harnesses.process`

Every harness has a runner class (`ClaudeRunner`, `CodexRunner`, `PiRunner`, `AgyRunner`, and a new `GrokRunner` for `grok -p`) that answers one `HarnessCompletion` with a `HarnessAnswer` (`ai_integration.harnesses.runner`); calls from code and the chat's one-shot questions both run on them. The library now depends on `imbue-mngr-grok`, for the isolation pins mngr sets on every grok it runs, which adds about 40 packages to an app that links it; only the grok runner imports it. `claude_p_task` accepts `model=None` for the account's default model, and a `max_thinking_tokens` like `claude_p_completion`'s.

The bare-print ratchet counts one more: the source of the grok runner test's stand-in CLI, which prints its answer like the other stand-ins. The dataclasses-import ratchet counts one fewer, since `account_calls` no longer imports `dataclasses`.
