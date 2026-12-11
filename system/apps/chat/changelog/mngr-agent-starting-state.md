The chat app reads mngr's new `STARTING` lifecycle state, which mngr reports while a `mngr create` of an agent still holds the host lock and the agent's process is not running yet. It replaces the seven-minute hold on a new agent's dead readings, so a new chat that mngr reads `STOPPED` really is stopped, also right after a chat server restart: it shows as stopped and a send starts it.

- A `STARTING` chat reads idle or working, not stopped: routines keep waiting on it, the main chat is not woken again, the chat list offers no "Restart chat" for it, and its first turn is not marked interrupted.

- A send to a grok that is being created goes to mngr's send, which waits for the create, rather than to grok's outbox.
