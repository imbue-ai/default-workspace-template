# The mock frame

While any of a new app is not real, the user sees it only inside the mock
frame: the `<name>-sketch` app, which puts a "UI Sketch" banner around the
app's pages and a note under the banner saying what is not real yet. While the
frame is up, `uv run --no-sync workspace-layout list` lists `<name>-sketch` in
the app's place, and the bare app stays out of the launcher.

## The commands

The window the user has is the frame's, so the app itself is never opened and
never refreshed (`verify_app.py --refresh`, `workspace-layout refresh --app
<name>`) while the frame is up. Every restart of the app registers it as an
ordinary app again, so until the app is real, every call that restarts it ends
with one of the first three commands below, which put the frame back.

`MOCK_FRAME` stands for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py`.
Chain each of those three after the restart with `&&`, in the same tool call;
`down` alone goes before the restart, as shown under the table. The `build-app`
skill makes the first framing.

| When | Command |
|---|---|
| A round that changes nothing real | `MOCK_FRAME refresh --app <name>` |
| What is real has changed | `MOCK_FRAME up --app <name> --note "<the new note>" --refresh` |
| The frame has no window open | `MOCK_FRAME up --app <name> --open` |
| The app is real | `MOCK_FRAME down --app <name>` |

- `refresh` re-frames the app with the frame's current note and reloads the
  frame's window. With no frame up, it reloads the app's own windows.
- `up` without `--note` keeps the current note.
- `down` closes the frame's window, removes the frame, and puts the app back in
  the launcher as an ordinary app. Run it before the call that opens the app:

  ```bash
  uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py down --app <name> && uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<expected-heading-or-text>" --open
  ```

## A hand-built page

A hand-built page (a detached prototype, such as an HTML mock) belongs to no
app, so it has no `<name>-sketch` frame. Put it in front of the user in the same
"UI Sketch" banner with this, not a server and link of your own:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py up --name <slug> \
    --cwd <the page's directory> --port main --service-name <slug>-page \
    --preview-service-name <slug> --preview-title "<what it shows>" --inner-path /<page>.html \
    --preview-kind mock -- python3 -m http.server {port:main} --bind {host}
uv run --no-sync workspace-layout open <slug>
```

The server reads the page on every request, so after an edit only the window
needs reloading: `uv run --no-sync workspace-layout refresh --app <slug>`.

Once it is retired, close its window and tear it down:

```bash
uv run --no-sync .agents/shared/scripts/agents_shared/serve_isolated_instance.py down --name <slug> --close-windows
```
