- Every chat with an account gets an automatic name and reply suggestions, Antigravity and Pi chats included, asked through ai_integration's `complete()` on the chat's account; an Anthropic, OpenAI or Gemini API key is asked through litellm. A room and a chat from before accounts get neither.

- A name is asked with effort `off`: on Haiku 5.5 (`claude-haiku-5-5`) with thinking off for a Claude chat, on the newest small ("luna" or "mini") model for a ChatGPT sign-in, on the account's default elsewhere.

- Suggestions are asked at `medium` effort, in place of a 20,000-token thinking allowance: on Sonnet (`claude-sonnet-5-5`) for a Claude chat, on the newest "terra" model the account lists for a Codex chat. A model the account refuses is asked again on the one `complete()` picks, and a call over 15 seconds is logged. A Grok chat's prompts lead with their instructions, since grok 2.0.15 ignored a replaced system prompt on grok-4.7.

- The Codex model picker asks an account for its models through ai_integration, which keeps the list in the account folder for both.
