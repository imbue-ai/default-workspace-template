The shell's client-activity log records how the onboarding surfaces are used, beside the events it already keeps:

- `window_closed` for every window that closes, with the client that asked when one did (the close route now takes an optional `client_id`).

- `tour_started`, `tour_card_shown`, `tour_paused` and `tour_ended` for the show-around tour: what started a run, each card shown, and whether it was finished or left.

- `checklist_item_clicked` and `getting_started_action` (a tile, a template or app opened, one of its two actions, or its repository link), which a page reports through the new contract message `shell:onboarding-activity`.

- `provider_step_shown`, `provider_step_done`, `provider_connected` and `provider_disconnected`, which the chat app reports; the last two carry the account's `account_seq` and its `credential_kind` (`subscription`, `api_key` or `unknown`).

- `first_chat_suggestion_clicked`, which the chat app reports when a suggestion of the first conversation is picked: the client, the suggestion's fixed id and `is_owner`.

- `checklist_item_done` (an onboarding item became done, with an empty `client_id` and the checklist's `app`), `user_app_built` (an app the user built was first registered as one a person can open) and `owner_arrived` (the owner's first arrival, only in a workspace whose first boot left the bootstrap's new `log_owner_arrival` mark, so a workspace updated from an earlier release never writes it), which the shell writes itself, each once per workspace. It finds them as it starts, on a change of the registry or of the onboarding markers, which it now watches, and as a client arrives, and keeps what it has written in the new `onboarding_facts.json`.

`message`, `window_opened`, `window_input` and `window_closed` gain `is_owner`: whether the client the event names is the owner's (for a message, what the reporting app said of its sender), `null` when the event names no client.

The reported events are written through three new routes, `POST /api/onboarding-activity` (the owner's shell page), `POST /api/provider-activity` and `POST /api/first-chat-activity` (both loopback). Each refuses anything outside fixed sets and short identifiers, so no event holds text a person typed, a path, a title, or an account's name.

The first run's cover now frames the provider page with the client's id in its URL, so the page can say which client it was shown on.
