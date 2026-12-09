`migrate-workspace` brings the old workspace's chats over more faithfully:

- Chats from the old workspace's checkout are recreated in this workspace's checkout. Before this, they landed in the migrator's own worktree, and their transcripts were filed in the same folder as the migrator's own session, so cleaning up those chats could delete the migration chat's history. `recreate-agents` now always passes `--from`, using the new `--local-repo-root` (default `/home/user/workspace`) for chats from the checkout.

- Chat rooms are recreated, where before the create failed. A room comes back with its transcript, on no account, and running, created the way the chat app creates one.

- Recreated chats keep their titles. A chat that only ever ran on one agent also keeps its per-chat records (who wrote each message, naming, autocompact and fast-mode settings), copied to its new id; the records of a seeded or handed-off chat, or one whose account switch had not finished, stay where they were, and the ledger says so.

- The skill gives the command for copying app folders, leaving each `.venv` link behind, which arrived dangling and failed every app's first `app-install verify`.
