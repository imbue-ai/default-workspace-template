# terminal

The terminal app: a web terminal served by [ttyd](https://github.com/tsl0922/ttyd),
run as two supervisord programs declared in `system/supervisord.conf.d/`, each
running one of this package's entry points from the workspace venv
(`.venv/bin/terminal-app`, `.venv/bin/terminal-pty`), like every Python app:

- `terminal` (`terminal-app`) is the terminal origin. It serves the **wrapper pages**
  on 7681 (`pages.py`): `/?session=<name>` frames the session's ttyd page from the
  pty origin, reports its path and the session's title to the shell through the app
  contract (the shell's built module, served from this origin at
  `/_static/app_contract.js`), re-points the frame on `shell:navigate`,
  and passes the shell's `ttyd-focus` grant on to ttyd. On `shell:theme` it loads that theme's
  bundle (served from this origin at `/_static/themes/<path>`, `workspace_themes.flask_routes`) into an unseen frame,
  reads the theme's `--term-*` tokens there, and posts `{type: "terminal:theme", theme}` (xterm's color keys) into
  the pty frame, again on every load of that frame; `theme` is null under the standard theme, for a bundle that
  fails to load, or for a theme that sets no terminal tokens, which leaves xterm its own colors (the terminal is
  `[theming] mode = "none"`, so nothing else of it is themed). On a phone-sized page (the shell's rule: at most 500px one way and 1000px the other),
  with a coarse pointer (a phone; never a mouse-driven desktop window), it shows a key strip under the frame (Esc, Tab, a one-shot Ctrl, the arrows) that
  posts `{type: "terminal:key", key, ctrl}` and `{type: "terminal:ctrl", armed}` into
  the frame, followed by a `ttyd-focus`; the pty page posts
  `{type: "terminal:ctrl", armed: false}` back when a typed key used the Ctrl.
  Typing happens in the pty frame, on its own origin, out of the wrapper's sight,
  so the pty page posts `{type: "shell:input"}` to the wrapper (a pointer press or
  a key, at most once per 20 seconds) and the wrapper hands it up to the shell as
  the app contract's own input report, which is how the presence heartbeat reads a
  person typing in a terminal as active. The
  page fills `100svh` and nudges the frame a pixel after it loads and whenever the
  visual viewport resizes, so ttyd refits its grid; `POST /new` (the manifest's
  `new` launch path, posted by the shell with an optional `workdir`) allocates the
  lowest free `terminal-N`, creates its tmux session, and answers `{"path"}`, the
  page the shell then opens a window at (`docs/system/blueprint/post-launch-paths/`);
  `/api/sessions/<name>` is what the page refreshes from, `/api/health` the probe,
  `GET /api/schema` the OpenAPI document of these routes (the manifest's
  `api_schema_path`, built by the app SDK, `imbue.app_sdk`), and
  `POST /api/window-closed` (the manifest's `window_closed_path`) where the shell
  posts a closed window of the terminal so the window sweep below runs at once.
  It appends the `server_registered` discovery event to
  `$MNGR_AGENT_STATE_DIR/events/servers/events.jsonl` (`discovery.py`), recreates the
  remembered sessions, registers `app.toml` and 7681 through
  `system/scripts/forward_port.py`, and waits for `SIGTERM`.
- A load of a terminal window's page (`GET /`) that fails is answered with a page of
  the wrapper's own rather than the JSON the APIs answer (`page_failure`), on the
  page kit and drawn by the app contract's shared failure state (`mountFailureState`):
  a name no terminal can have, tmux not answering (with Try again, and no agent: every
  agent runs in that same tmux server), saved terminals that cannot be read or were
  written by a newer version (with "Ask an agent to fix this", handed the failure and
  its reason), and any other failure (with Try again and "Ask an agent to fix this"),
  the raw reason behind "See details". `PageFailure` says for each whether it owes the
  person help (`is_help_owed`) and what an agent is asked (`agent_fix`); a failure
  that owes help with nothing to ask an agent about offers "Report a bug" in its
  place. The remedies show once the shell's handshake says they can work, and the
  shell toasts a refused ask.
- `terminal-pty` (`pty_main.py`) is ttyd itself, on its own internal origin
  (`system/apps/terminal_pty/app.toml`, port 7683), framed by the wrapper. It writes
  the ttyd dispatch scripts into `data/.state/terminal/commands/` (`dispatch.py`):
  `session.sh` attaches to a `terminal-N` tmux session by the id and creation time
  recorded under `data/.state/terminal/sessions/<name>` (falling back to `tmux
  new-session -A` by name, which creates the session when tmux lost it, when there is
  no record, or when the session under that id is a later server's); `workdir.sh` opens a shell in a
  directory; `agent.sh <name> [view]` attaches to an mngr agent's tmux window for
  the chat UI's terminal back face, read-only and size-ignored when the chat's
  window is viewed. The ttyd URL `?arg=_&arg=<key>&arg=...` runs
  `commands/<key>.sh` with the remaining arguments. A terminal that ends for a reason
  the person should be told -- tmux would not attach or create the session (or
  failed in its first seconds), tmux ended it with an error, or `workdir.sh`'s folder
  is gone -- prints a private OSC sequence (`pty_page.TERMINAL_ENDED_OSC`: the kind
  and the base64 of tmux's text or the folder) and holds the pane; the script added
  to ttyd's page posts it to the wrapper as `{type: "terminal:ended", kind, detail}`,
  and the wrapper draws the reason in place of ttyd's "Connection Closed" with the
  shared failure state on its dark surround, tmux's text or the folder behind "See
  details": Try again and "Ask an agent to fix this" for a terminal that could not
  start; Start a new terminal and the ask for one tmux ended with an error (and for a
  kind the wrapper does not know); Start a new terminal alone for one that could not
  open because its folder is gone. Start a new terminal posts `POST /new` from the
  page and moves the window to the new terminal; a press that fails raises a lasting
  toast (the contract's `mountToast`) and leaves the ending as it was. The wrapper
  loads the contract unframed too, where an ending offers only its own button. The
  user's own exit prints nothing, so ttyd's overlay, which reconnects, stays its
  answer.
  `terminal-pty` decompresses the OSC 52-capable
  ttyd web client the `imbue-mngr-ttyd` package ships, adds the script in `pty_page.py`
  before its closing body tag, and serves it via `ttyd -I`, falling back to
  the stock client (with a warning) when the asset is missing or will not decompress,
  and serving the client without the script (with a warning) when it has no closing
  body tag; then it registers its manifest and port, and execs
  `ttyd -p 7683 -a -t disableLeaveAlert=true [-I index.html] -W bash -c <dispatch>`.
  The script feeds the wrapper's strip keys to xterm (`window.term`, which the
  patched client exposes) with the sequences xterm sends for them, sets the wrapper's
  `terminal:theme` palette on xterm once `window.term` exists (null puts xterm's own colors back), applies an armed
  Ctrl to the next typed key by wrapping xterm's internal `triggerDataEvent`, and
  focuses xterm when the terminal is tapped (iOS raises the soft keyboard only for a
  focus made in a tap on the focused frame itself). It also sets `autocomplete="off"`
  on the textarea xterm types into (`window.term.textarea`), on every device, as soon
  as xterm makes one: a phone's keyboard otherwise holds each word back to offer
  suggestions, and on Android that attribute is the one Chromium turns into the
  keyboard's no-suggestions flag (the `autocorrect`, `autocapitalize` and `spellcheck`
  xterm sets itself are not). The chat's terminal back face frames this same page,
  so it gets the same.

## Terminals

`sessions.py` (`TmuxSessionSource`) keeps the app's own terminals. Names are the
ones the app allocates, `terminal-N`, and never change. The list is every
non-`mngr-` tmux session whose name can be a session name (a hand-made session
with, say, a space in its name is skipped) plus every terminal the store
remembers that tmux no longer has (stopped). A remembered terminal is matched
to its live session by tmux's session id together with the session's creation
time (an id is unique only for one server's lifetime: the server a container
restart brings up hands the same ids out again, so the creation time tells a
terminal's session apart from a later server's under the same id; a side that
knows no creation time matches on the id alone), so a session renamed inside
tmux keeps its name and its title; a session no record holds falls back to
the record of its name when that record's own session is not live (a record
that holds no id, or a session the dispatch created on attach; a session
that only carries the old name of a terminal whose own session is live is
skipped, whichever tmux lists first), and one with no record at all lists under
its own name. A window of the terminal shows the wrapper page, `/?session=<name>`;
the wrapper frames `/?arg=_&arg=session&arg=<name>&arg=<workdir>` on the pty
origin (the workdir argument always sent, empty for none), with `&arg=view`
appended while the shell's handshake says the window is viewed on somebody
else's desktop (the multiplayer spec, section 8.3), and `session.sh` receives
the name, the directory, and the viewer marker as its arguments: for a viewer
it attaches read-only and as a client tmux never sizes the window by
(`tmux attach -r -f ignore-size`), names the session exactly when the record
does not verify (`-t =<name>`, never tmux's prefix match, so a viewer of a
lost `terminal-1` is refused rather than shown `terminal-10`), and never
creates the session. A framed wrapper points the pty frame only once the
shell's handshake has said whether the window is viewed, so a viewed terminal
never attaches writable first; when no handshake comes within two seconds it
attaches plainly, and an unframed wrapper points at once.
A terminal created through `new` always carries a workdir: the `workdir` param
when the create gave one, else the directory the app runs from (the workspace
root under supervisord); a record of a hand-made session holds none, and a
session recreated for it starts in the default.

- `new` (optional `workdir`) allocates the lowest free `terminal-<N>` over the
  live and remembered names and creates the tmux session at once (`tmux
  new-session -d -s <name> -c <workdir> <session command>`), so the terminal
  is live from the start. The session command runs the login shell through
  `system/services/oom_priority/bin/oom_tag_service.py terminal-session`, which
  puts the shell and everything run in it in the `terminal-session` memory band
  (the user-service level; a pane would otherwise inherit the tmux server's
  protected 0). The session id and creation time are recorded in the store and, as two
  lines, under `data/.state/terminal/sessions/<name>`, which `session.sh`
  attaches by.
- At startup the app recreates the session of every remembered terminal tmux
  no longer has (a container restart clears the server), adopts a live one it
  finds by id or by name, and leaves alone a terminal the user stopped
  (`is_stopped` in the store).
- The source also carries the terminal's own verbs: delete (what the window
  sweep calls) kills the live session by its id, forgets the record, and drops
  the id file, refusing an `mngr-` session; rename changes only the title (the name and the tmux session name
  stay; a title that canonicalizes to nothing under
  `app_manifest.primitives.canonical_name_from_title` is refused, and one whose
  canonical form collides with another terminal's title, case-insensitively, is
  a conflict); stop kills the session and remembers the terminal as stopped (a
  hand-made session gains a record so it can be started); start recreates the
  session in the record's workdir, and is a no-op for a live terminal.
  Allocator-minted names keep deriving their title (`Terminal 3` for
  `terminal-3`) until renamed.

Session switching inside tmux is not reported to the shell: a window shows the
session in its URL, and a reload reattaches to that session.

## A terminal lives as long as a window shows it

`window_sweep.py` (`WindowSweeper`) reads the shell's desktops
(`GET /api/desktops` on `MINDS_WORKSPACE_SERVER_URL`, through
`workspace_layout.windows`) and hands the terminal's window paths to
`TmuxSessionSource.sweep_windows`: a remembered terminal some window shows is
marked window-seen in the store (`is_window_seen`), and one that was marked and
no window shows any more is deleted. A terminal no window has ever shown (a
hand-made session, one an agent opened with nobody watching) is never collected,
and a shell that cannot be read is a
skipped sweep, never an empty desktop. The sweep runs every 90 seconds and at
once whenever the shell posts a closed window to `/api/window-closed`; the
terminal the posted path names is marked window-seen first
(`TmuxSessionSource.mark_window_seen`), so a terminal whose window opened and
closed between two sweeps is still collected, and the sweep reads the shell
for what is shown now. The design is
`docs/system/specs/window-bound-resources.md`.

The store, `data/.apps/terminal/instances.json` (`store.py`; app data, beside
the other apps' stored records, while `data/.state/terminal/` holds only the
dispatch scripts and session id files), holds
`{name, title, workdir, session_id, session_created, is_stopped}` per
remembered terminal and is rewritten atomically. It keeps the file name it has
always had, so a workspace upgraded onto this release keeps its terminals.

`terminal_tmux.conf` holds the in-memory-persistent-terminals tmux settings
(scrollback and window sizing); it is sourced from `~/.tmux.conf`, which the
main create template writes.

## Tests

`uv run --no-sync pytest system/apps/terminal` from the repo root. The unit tests drive
the real source and tmux client over a fake `tmux` on `PATH`
(`testing.py`); `test_terminal_app.py` runs `terminal-app` and `terminal-pty`
as processes, the latter around a fake `ttyd`; `test_phone_keys.py` (marked
`browser`) drives the wrapper page's key strip in Chromium against a recording
frame, a stub `window.term`, and the real patched ttyd client with the script added,
where it also checks the `autocomplete="off"` on xterm's textarea;
`test_terminal_theme.py` (also `browser`) checks that a theme the shell sends reaches xterm as its palette.
