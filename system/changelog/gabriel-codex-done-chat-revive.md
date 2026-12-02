mngr is pinned to a public export of the mngr `gabriel/codex-done-chat-revive` branch. It carries mngr's `start_agent_for_delivery`, which the chat app's sends now call, and its reading of a codex agent whose daemon died as DONE.

The chat app's tests gain a `real_codex` marker for tests that run the real codex binary against a loopback stand-in for the OpenAI Responses API. Like `real_claude`, a plain run and CI's offload groups leave them out.
