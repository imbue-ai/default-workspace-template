The chat server's idle loop wakes every five seconds instead of every half second. The interval only bounds how long `shutdown()` waits, which nothing calls on the live server: a stop signal ends the process.

The four once-a-second file pollers (background-task markers, the account index, each agent's model state and its compacting marker) run their passes one after another on one thread, so the idle app wakes once a second for them rather than four times. Each poller keeps its own stamps and callbacks, and a pass whose listing raises is now logged and retried on the next pass instead of ending its poller.

The auto-open flush thread no longer wakes every three seconds when no chat is owed its window; it waits for the next chat to be owed one, and retries every three seconds only while one is.
