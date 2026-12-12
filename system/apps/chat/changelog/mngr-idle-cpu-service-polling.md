The chat app wakes less while nothing is happening, with nothing a person sees arriving later.

- The five once-a-second file pollers (background-task markers, the account index, model state, compacting markers, active markers) run on one thread instead of five. A pass whose listing raises is logged and retried instead of ending its poller.

- The reply-draft publisher still reads a looked-at chat's draft every 0.3 seconds, but with no chat looked at it waits for a chat stream to open, a presence report or a watcher to start (at most two seconds) instead of waking three times a second.

- A Claude chat's once-a-second refresh reads `claude_session_id_history` only when the file changed or names a session with no file yet (measured on one workspace's Claude agents: about 1.2 ms of CPU per refresh down to 0.7 ms).

- File watches are scheduled for changes only, so reads under a watched folder, such as each watcher listing its subagents folder every second, no longer wake every watcher's watch threads (nine idle Claude watchers: 0.014-0.017 cores down to about 0.010).

- The auto-open thread no longer wakes every three seconds when no chat is owed its window.

- The server's idle loop wakes every five seconds instead of every half second. Nothing shuts this server down, and a stop signal still ends the process at once.
