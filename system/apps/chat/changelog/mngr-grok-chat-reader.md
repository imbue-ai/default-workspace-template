The chat app has a reader for a Grok Build agent's transcript. A new `harnesses/grok` package turns mngr's common transcript of a grok agent (`events/grok/common_transcript/events.jsonl`, with the tool results mngr records from grok 2.x's hooks) into the chat's events: user and assistant messages, tool calls under grok's own tool names with their output, a `Task` call as a sub-agent card with a conversation of its own, "Interrupted." for the calls a cancelled turn left open, grok's own injected text as a notice, and a failed turn as an error message (a usage limit as a rate-limit error, a rejected credential as a sign-in error). Its activity tracker follows mngr's lifecycle and `active` marker.

Nothing registers grok as a harness yet, so no chat reads through it and grok is offered nowhere.

A sub-agent card is drawn for any call whose parser stamped the sub-agent fields, rather than for a tool named `Agent`.
