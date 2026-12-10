- A new app's UI sketch is answered from its own window. The sketch's banner carries "Looks good, build it", which sends that message to the chat that made the sketch as whoever pressed it, and "Request changes", which brings that chat forward. Both are disabled for someone viewing another person's desktop.

- A sketch is either working or plainly not built. The interactions the user described and simple in-page ones (tabs, expanding a row) work on made-up or sample data; any other control is marked `data-not-built`, and using it shows "Not built yet" in the frame. The scaffolded page script carries that hook.

- The sketch leaves the screen while it changes and once it is confirmed. The agent closes the sketch's window before working on feedback (`mock_frame.py close`, new) and reopens it when the next round is ready. On confirmation it takes the sketch down and shows nothing of the app until the app reads its real data. The half-real stage, in which the app stayed framed while parts of it became real, is gone from `build-app` and `fetch-process-show`.

- A sketch, whether a new app's or a hand-built page, is seen only in the window the agent opens. Its window carries no Share button, and it is not in the sharing menu, the start menu or on the desktop. `mock_frame.py status` (new) says whether an app is framed, now that no app list shows it.

- The sketch's window lays itself out at a phone's width, so a sketch opened on a phone gets the phone's layout. On a narrow screen its answer buttons take a row of their own. The sketch itself is kept readable on a phone: a fluid layout, without a separate phone design.

- The detail of what a sketch holds moved from `build-app`'s SKILL.md into its new `references/sketch-content.md`.
