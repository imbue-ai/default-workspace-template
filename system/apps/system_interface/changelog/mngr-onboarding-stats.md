The shell's client-activity log records how the onboarding surfaces are used, beside the events it already keeps:

- `window_closed` for every window that closes, with the client that asked when one did (the close route now takes an optional `client_id`).

- `tour_started`, `tour_card_shown`, `tour_paused` and `tour_ended` for the show-around tour: what started a run, each card shown, and whether it was finished or left.

- `checklist_item_clicked`, `checklist_item_done` (an entry the checklist shows as done) and `getting_started_action` (a tile, a template or app opened, one of its two actions, or its repository link), which a page reports through the new contract message `shell:onboarding-activity`.

- `provider_step_shown`, `provider_step_done`, `provider_connected` and `provider_disconnected`, which the chat app reports.

They are written through two new routes, `POST /api/onboarding-activity` (the owner's shell page) and `POST /api/provider-activity` (loopback). Both refuse anything outside fixed sets and short identifiers, so no event holds text a person typed, a path, a title, or an account's name.

The first run's cover now frames the provider page with the client's id in its URL, so the page can say which client it was shown on.
