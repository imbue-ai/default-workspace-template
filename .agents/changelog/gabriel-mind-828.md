- A preview is answered from its own window. Under the previewed app sit "Looks good, build it" (a new app's UI sketch) or "Looks good, apply it" (update-app's preview of a change), which sends that message to the chat that put the preview up as whoever pressed it, and "Request changes", which brings that chat forward. Both are disabled for someone viewing another person's desktop.

- The preview window is redesigned on the workspace's design system. The dark banner, its description and the agent's note under it are gone: the app sits on a rounded stage in a pale yellow frame, with the answer buttons in a bar beneath it, and the window is titled "UI Preview · <app>" for a sketch or "Preview · <app>" for a change. How a send went appears as a toast over the stage. The frame follows the workspace's colour, fonts and theme. `mock_frame.py --note` and `serve_isolated_instance.py --preview-note` are removed; the agent says what is made up or not built in the chat.

- A sketch is either working or plainly not built. The interactions the user described and simple in-page ones (tabs, expanding a row) work on made-up or sample data; any other control is marked `data-not-built`: hovering it shows a "Not built yet" tooltip above it, and clicking it shows a callout by the click saying the sketch only shows how the app will look. The scaffolded page script reports those controls to the frame.

- The sketch leaves the screen while it changes and once it is confirmed. The agent closes the sketch's window before working on feedback (`mock_frame.py close`, new) and reopens it when the next round is ready. On confirmation it takes the sketch down and shows nothing of the app until the app reads its real data. The half-real stage, in which the app stayed framed while parts of it became real, is gone from `build-app` and `fetch-process-show`.

- A sketch, whether a new app's or a hand-built page, is seen only in the window the agent opens. Its window carries no Share button, and it is not in the sharing menu, the start menu or on the desktop. `mock_frame.py status` (new) says whether an app is framed, now that no app list shows it.

- The sketch's window lays itself out at a phone's width, so a sketch opened on a phone gets the phone's layout. On a narrow screen its answer buttons grow to touch size. The sketch itself is kept readable on a phone: a fluid layout, without a separate phone design.

- The detail of what a sketch holds moved from `build-app`'s SKILL.md into its new `references/sketch-content.md`.
