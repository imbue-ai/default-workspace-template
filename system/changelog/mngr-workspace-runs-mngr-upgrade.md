New template setting `system/config/updates.toml`: `upgrade_agents` (on by default) says whether an update rewrites existing agents' mngr-written hooks and scripts with the mngr it installs, both the agents it finds stopped when it lands or is rolled back and the chats it restarts. Set it to `false` to keep updates from touching existing agents' files.

`message_chat.py --interrupt` asks the chat app to rewrite the restarted agent's mngr-written files unless that setting is off, and says on stderr when the restart left them as they were.
