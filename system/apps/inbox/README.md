# inbox (the app)

The inbox app keeps the workspace's notifications as data under `data/.apps/inbox/`, so that a
notification sent while nobody is looking waits, and one viewed on any device clears on all of them.
It has no window. Senders inside the workspace post to it, and the owner's clients read and clear it
through the shell's workspace route `/api/workspace/notifications/<version>/<operation>`.
