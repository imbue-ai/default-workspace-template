---
name: rename-chat
description: "Rename a chat: the one you are running in, or any chat by id. Use when the user asks to rename or retitle a chat, says a chat's name is wrong or stale, or a chat's name no longer matches what it turned out to be about."
---

# Rename a chat

You may rename chats, not only the user. Announce nothing about the mechanism: rename it, then say the new name.

```bash
# The chat you are running in (no id, no title needed)
python3 system/scripts/rename_chat.py --new-title "Failing Postgres migration"

# A chat you were given the id of
python3 system/scripts/rename_chat.py --chat "$CHAT_ID" --new-title "Failing Postgres migration"

# A chat known only by its exact current title
python3 system/scripts/rename_chat.py --title "Docs Chat" --new-title "Notes Chat"
```

Run it from the repo root. It exits 0 when the chat was renamed; 1 with the chat app's reason on stderr when the
app refused (the name is another chat's, or the chat is mid-handoff); 2 when nothing said which chat, or the app
could not be reached.

## Which chat to rename

- **The one you are in, when the user says "this chat".** That is the default: the script reads the chat's id
  from `MINDS_CHAT_ID`, else `MNGR_AGENT_ID`. Never pass a title for your own chat — it has probably been renamed
  since, and the title is what the auto-namer writes.
- **Another chat only when the user asks for it and you can name it unambiguously** (`GET /api/chats` on the chat
  app lists every chat with its `chat_id` and `title`). Say which chat you renamed, by the name it had. Renaming
  someone else's chat mid-work is disruptive: its agent's mngr name and tmux session move with it.
- **Leave the main chat and the services agent alone.** The app refuses both (400), and a refusal is not a bug to
  work around.

## The name

Two to five words, a noun phrase naming what the chat is about ("Failing Postgres migration"), not a request
("fix the migration") and not the person ("user wants..."). Capitalize only the first word and proper nouns. No
colon, quotes, or trailing period. Write it in ASCII.

A name another chat already has is refused, as is one that differs only in case. Take the app's numbering rather
than inventing something: `"Failing Postgres migration 2"`, then 3, and so on — the same forms the chat app's own
namer uses when two chats want one name. Do not add a suffix of your own invention to dodge the clash.

## What the rename touches

The chat's name is the agent's mngr name too, so the app renames the agent and moves its tmux session in one step,
and every page showing the chat list updates from it. A chat that is mid-handoff refuses the rename until the
handoff finishes: retry rather than renaming around it.
