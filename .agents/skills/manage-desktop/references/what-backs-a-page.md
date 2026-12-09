# What backs a page, and who ends it

The shell knows windows and pages, not what backs them. What an app's page
stands for (a chat's agent, a terminal's tmux session, the Screen's programs)
is the app's own to name, stop, or end:

| Goal | Where it lives |
|---|---|
| Retitle a chat / a terminal | the chat's own route: `POST <chat url>/api/chats/<id>/rename`; the terminal offers no rename route |
| Stop or start what backs a page | the app's own route (the chat's stop route; the Screen service's `POST /browsers/<name>/stop` and `.../start` for the browser) |
| End a chat | the chat's own destroy route; closing a chat window ends nothing |
| End a terminal | `close` its last window: the terminal deletes a session no window shows |
| End the browser | it runs on the Screen until the user quits it from inside, `POST /browsers/<name>/stop` ends it (profile and tabs kept), or the Screen is quit; closing the Screen's window ends nothing |
| Open another chat | the chat root page (`open chat`), or `show chat --path "/?chat=<id>" --showing "/<id>" --repoint /` to show it in the pinned chat window |
| Drive the Screen (the workspace's one streamed Linux desktop, the `screen` app) | the `screen` command (`uv run --no-sync screen run\|windows\|activate\|shot\|control ...`, the `use-screen` skill), never the layout ops: its window shows the desktop, and `open screen` is one window of it; the stack never stops when its window closes |
