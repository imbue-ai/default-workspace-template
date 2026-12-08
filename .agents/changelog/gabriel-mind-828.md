- A new app's UI sketch is answered from its own window. The sketch's banner carries "Looks good, build it", which sends that message to the chat that made the sketch as whoever pressed it, and "Request changes", which brings that chat forward. Both are disabled for someone viewing another person's desktop.

- A sketch is either working or plainly not built. The interactions the user described and simple in-page ones (tabs, expanding a row) work on made-up or sample data; any other control is marked `data-not-built`, and using it shows "Not built yet" in the frame. The scaffolded page script carries that hook.

- The sketch leaves the screen while it changes and once it is confirmed. The agent closes the sketch's window before working on feedback (`mock_frame.py close`, new) and reopens it when the next round is ready. On confirmation it takes the sketch down and shows nothing of the app until the app reads its real data. The half-real stage, in which the app stayed framed while parts of it became real, is gone from `build-app` and `fetch-process-show`.

- The detail of what a sketch holds moved from `build-app`'s SKILL.md into its new `references/sketch-content.md`.
