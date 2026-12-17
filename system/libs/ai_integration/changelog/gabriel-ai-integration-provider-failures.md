A call that the provider refuses now says why. A Claude plan at its usage limit used to fail with an empty message, "claude -p exited 1: ", because `claude -p` reports the limit on stdout and the library read only stderr; the error now carries Claude's own words ("You've hit your 5-hour limit · resets ...").

- `ProviderCallError` has a `kind` (a new `AIFailureKind` in `ai_integration.data_types`), and two new subclasses for the cases a caller acts on: `ProviderUsageLimitError` (the plan has run out; another account can answer) and `ProviderAuthError` (the credential was refused, or its credit is spent). Every runner sets them: `claude -p`, `codex exec`, `pi`, `agy`, `grok` and litellm.

- A completion on a ChatGPT sign-in whose small model hits a usage limit or a refused credential raises at once rather than asking the account's default model, which would meet the same account; a failure on the default model keeps its kind.

- A `pi` that exits non-zero reports the failure its output records, rather than "no output" or whatever else it wrote to stderr.

- The rules that decide a failure's kind move here from the chat app, in `ai_integration.failures` and one `ai_integration.harnesses.<name>.failures` per harness, so a chat and a call from code classify a failure the same way.
