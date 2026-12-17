# The mock frame

While a new app is a UI sketch, the user sees it only inside the mock frame:
the `<name>-sketch` app, a window titled "Sketch: <app>" that holds the
app's pages in a pale yellow frame that runs on into its title bar, with a
dashed outline where the app's icon will be, and the user's two answers as
buttons under the pages.
The frame carries no other text: what is made up or not built yet is said in
the chat. "Looks good" sends that message to the chat that put the sketch up;
"Request changes" brings that chat forward. A control marked
`data-not-built` in the sketch is labelled "Not built yet" on hover, and a
click on it is answered with a callout saying so. Neither
the frame nor the bare app is on the launcher, the desktop or any share
surface, and `uv run --no-sync workspace-layout list` lists neither: the app's
own manifest keeps it internal until the real app takes the sketch's place.
`status` (below) says whether a frame is up.

## Contents

- The commands
- What the window shows
- A hand-built page

## The commands

The window the user has is the frame's, so the app itself is never opened and
never refreshed (`verify_app.py --refresh`, `workspace-layout refresh --app
<name>`) while the frame is up. Every restart of the app clears what keeps it
running with no window of its own, so until the sketch comes down, every call
that restarts it ends with `up` or `refresh`, which put the frame back.

`MOCK_FRAME` stands for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py`.
Chain `up` and `refresh` after the restart with `&&`, in the same tool call;
the others stand alone. The `build-app` skill makes the first framing, and
says when the real app goes live: the command that swaps it in takes the
frame down itself.

| When | Command |
|---|---|
| Feedback arrived, before you change the sketch | `MOCK_FRAME rebuilding --app <name>` |
| The next round is ready, or the frame has no window open | `MOCK_FRAME up --app <name> --open` |
| The app restarted, its window open | `MOCK_FRAME refresh --app <name>` |
| The user accepted the sketch, and the real app is not on screen yet | `MOCK_FRAME finalizing --app <name>` |
| The real app is ready but waits for the user's word | `MOCK_FRAME ready-to-switch --app <name>` |
| The sketch is dropped, before the app is removed | `MOCK_FRAME down --app <name>` |

- `rebuilding` keeps the frame's window up but puts a loading animation in
  the sketch's place and "Rebuilding based on your feedback" in
  place of its buttons, so the user never sees a sketch half-way through a
  change. Never close the window between rounds. If your chat goes idle before
  the next `up` (you ended the turn, or were stopped), the window says the
  rebuild stopped, so show every round you start in the same turn.
- `up` puts the sketch and its two buttons back, ending a rebuild, a
  finalizing or a wait for the switch: an open window loads the round in place
  and is raised, and a window the user closed is opened again. Without
  `--path` it keeps the current page. The buttons answer to the chat that
  first put the frame up, however often it is put up again, until `down`.
- `refresh` re-frames the app as it was and reloads the frame's window; during
  a rebuild or a finalizing it leaves that showing. With no frame up, it
  reloads the app's own windows.
- `finalizing` puts a loading animation in the sketch's place and
  "Finalizing your app" in place of its buttons. It lasts while your chat, or
  the worker building the app behind the sketch, is busy; once neither is,
  the window says the work stopped.
- `ready-to-switch` keeps the sketch on screen and puts "Ready when you are"
  and a "Use the real app" button in place of its buttons. The button sends
  that message to the chat that put the sketch up.
- `status` prints `framed` while a frame is up and `not framed` otherwise: how
  to tell an app still framed as a mock from an ordinary one.
- `down` closes the frame's window, removes the frame, deletes the sketch's
  copy of the user's data (`data/.apps/<name>/sketch-data/`), and registers
  the app from its manifest again, which still keeps it off the launcher and
  every share surface: only going real makes it an ordinary app.

## What the window shows

The window never closes between rounds, or between the user's yes and the
real app opening.

| State | What the window shows |
|---|---|
| Ready | The sketch, with "Looks good" and "Request changes" |
| Rebuilding | A loading animation, and "Rebuilding based on your feedback" |
| Finalizing | A loading animation, and "Finalizing your app" |
| Real app ready, held | The sketch, with "Ready when you are" and a button "Use the real app" |
| Stopped | That the rebuild or the finalizing stopped, with a button back to the chat |

## A hand-built page

A hand-built page (a detached prototype, such as an HTML mock) belongs to no
app, so it has no `<name>-sketch` frame. Put it in front of the user in the same
frame with this, not a server and link of your own; its buttons answer to the
chat that runs it:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py up --name <slug> \
    --cwd <the page's directory> --port main --service-name <slug>-page \
    --preview-service-name <slug> --preview-title "<what it shows>" --inner-path /<page>.html \
    --preview-kind mock -- python3 -m http.server {port:main} --bind {host}
uv run --no-sync workspace-layout open <slug>
```

The server reads the page on every request. For a round of changes, show the
rebuild before you edit, and end it once the page is ready; the window loads the
page again in place:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py rebuilding --name <slug>
# ...edit the page...
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py rebuilt --name <slug>
```

Once it is retired, close its window and tear it down:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py down --name <slug> --close-windows
```
