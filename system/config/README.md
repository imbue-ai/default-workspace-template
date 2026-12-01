# system/config/

Tracked workspace configuration:

- `parent.toml` - The upstream template repository this workspace pulls
  updates from (used by the update-self skill).
- `updates.toml` - How an update treats the workspace's existing agents:
  `upgrade_agents = false` stops an update that moves mngr from rewriting the
  mngr-written files of the agents it finds stopped and of the chats it
  restarts (used by the update-self skill and `message_chat.py --interrupt`).

Configuration written at runtime (backup settings, GitHub sync) lives in
`data/system/` instead, so it can never be committed by accident.
