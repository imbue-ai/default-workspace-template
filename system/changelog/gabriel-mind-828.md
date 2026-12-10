- `message_chat.send_through_chat_app` (and `post_json`) can pass on an `X-Imbue-Identity` header, so a message relayed for someone, such as a UI sketch's "Looks good, build it" button, is said by them rather than by the owner.

- The preview frame's server (`preview_wrapper_server.py`) runs from the root venv rather than as a bare script, since it now serves the design system's page kit, themes and fonts; it is no longer listed among the bare entry points.
