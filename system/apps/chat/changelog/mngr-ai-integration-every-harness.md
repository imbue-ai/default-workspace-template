- Every chat with an account gets an automatic name and reply suggestions, Antigravity and Pi chats included, asked through ai_integration's `complete()` on the chat's account; an Anthropic, OpenAI or Gemini API key is asked through litellm.

- A name is asked with effort `off`: `claude-haiku-4-5` with thinking off on a Claude sign-in, the newest "luna" model on a ChatGPT sign-in, the account's default elsewhere.

- Suggestions are asked at `medium` effort, on Sonnet (`claude-sonnet-5-5`) on an Anthropic account, in place of a 20,000-token thinking allowance; a ChatGPT sign-in now runs them on its small "luna" model rather than a "terra" one. A Grok chat's prompts lead with their instructions, since grok 2.0.15 ignored a replaced system prompt on grok-4.7.

- The Codex model picker asks an account for its models through ai_integration, which keeps the list in the account folder for both.
