A message sent to a grok chat right after its workspace restarted is delivered again. The chat app reads a young chat it has not yet seen running as UNKNOWN, and a grok send there was held as a queued chip that nothing typed; the message route now starts any agent the chat cannot read as alive before it sends, as it already did for a stopped one, and grok's own send-now types the held messages through mngr's send, which starts a grok that is down.

- A message held for a grok or antigravity agent whose process then ended is no longer dropped when the agent starts again. It is never typed into the new process: it is returned, and the composer of the page showing the chat takes it back into the message box with a notice that it was not sent. Returned messages survive a chat app restart and a restart of the agent until a page takes them, and Stop hands them back too.

- A message a held-queue flush is typing when the agent's process changes is left to that flush, so a send that fails there is tried again rather than lost.

- A message sent to an antigravity agent is held for the process running when it was sent, so a send that starts a stopped agent is delivered to it.
