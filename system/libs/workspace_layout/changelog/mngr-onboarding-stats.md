`ShellLayoutInterface` gains `record_provider_activity`, which posts a `ProviderActivityReport` to the shell's new loopback route `POST /api/provider-activity`: an AI provider connected or removed, or the first run's provider page shown or left, as a `ProviderLane` and a count of connected accounts, with the account's seq and its `ProviderCredentialKind` for a sign-in or removal, never an account's id or name. It is best-effort like the other reports, and a shell that does not have the route yet is a debug log.

It also gains `record_first_chat_suggestion`, which posts a `FirstChatSuggestionReport` to the new loopback route `POST /api/first-chat-activity`: a suggestion of the first conversation picked, by its `FirstChatSuggestionId`, one of a fixed set.

`ClientActivityReport` gains an optional `is_owner`: whether the sender of the message is the workspace's owner, which the shell writes on the `message` event. A reporter that leaves it out is recorded as not saying.
