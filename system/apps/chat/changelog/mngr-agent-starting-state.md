The chat app reads mngr's new `STARTING` lifecycle state, which mngr reports while a create or start of an agent still holds the host lock and the agent's process is not running yet. It replaces the seven-minute hold on a new agent's dead readings, so a new chat that mngr reads `STOPPED` really is stopped, also right after a chat server restart: it shows as stopped and a send starts it.

- A `STARTING` chat reads idle, not stopped: routines keep waiting on it, the main chat is not woken again, and a turn marker or transcript left by the previous process does not make it read working.

- A send to a starting grok goes to mngr's send, which waits for the start, rather than to grok's outbox.

- A restart, which mngr reports as alive and then `STARTING`, drops the replaced codex daemon's connection.

- After this server starts an agent, it lists it waiting at once whether the observe stream last read it dead or starting.
