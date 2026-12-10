The chat server's idle loop wakes every five seconds instead of every half second. The interval only bounds how long `shutdown()` waits, which nothing calls on the live server: a stop signal ends the process.

The four once-a-second file pollers (background-task markers, the account index, each agent's model state and its compacting marker) run their passes one after another on one thread, so the idle app wakes once a second for them rather than four times. Each poller keeps its own stamps and callbacks, and a pass whose listing raises is now logged and retried on the next pass instead of ending its poller.

The auto-open flush thread no longer wakes every three seconds when no chat is owed its window; it waits for the next chat to be owed one, and retries every three seconds only while one is.

The reply-draft publisher no longer wakes three times a second while no chat is looked at. It still reads a looked-at chat's draft every 0.3 seconds; with none looked at it waits until a chat stream opens, a page reports its presence, or an agent's watcher starts, and otherwise lists the looked-at chats every two seconds.

A Claude chat's watcher no longer reads `claude_session_id_history` on every once-a-second refresh. It stats the file and reads it again only when the file changed, or while a session it names has no file on disk yet. Measured on two of this host's agents, the refresh went from about 1.2 ms of CPU to about 0.7 ms.

The chat's file watches (every Claude chat on an account shares one recursive watch of its projects tree) are scheduled for changes alone, so a read anywhere under a watched folder, including each watcher's own listing of its subagents folder every second, no longer wakes the watch threads or reaches every watcher's handler only to be dropped. Measured with nine idle Claude watchers over a copy of this host's projects tree: 0.014-0.017 cores before, about 0.010 after.
