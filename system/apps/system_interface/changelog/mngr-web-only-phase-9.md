New workspace route `POST /api/workspace/chats/<chat id>/message` (operation `chats.message.send`), which the hosted web client uses to tell an agent the verdict on a permission request. The chat app admits a request from no other site, so the shell takes the message and passes it on.

- The body is `{"message", "message_id"}`, both strings and no other field. The shell passes the two over loopback to the path the chat app's manifest names (`chat_message_path`), with the identity the request arrived under. It names no app: it asks the first registered app that declares the path.

- The answer is the chat app's, under its status and with every field of its body: `200` or `202` for a message it took, and its refusal under `400`, `404`, `409`, `500` or `503`.

- Only the owner is admitted. A visitor, whatever their grant, and a visiting agent are answered `403 OWNER_ONLY`, and the chat app is not asked.

- When no registered app declares the path, or the one that does is not running, does not answer within 120 seconds or answers something else, the answer is `503 CHAT_UNAVAILABLE`.

- It is a route the web client's page may call, as every workspace route is. The request guard now reads the routes' Flask rules from `WORKSPACE_ROUTE_RULES`, since this route is the first with a variable part in its path.
