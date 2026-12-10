---
name: manage-desktop
description: Use to open, arrange, or close windows on the user's desktop (open an app or a page, show a page, focus, place, minimize, maximize, close, navigate, refresh), switch or read desktops, edit a desktop's shortcuts or wallpaper, or work out which screen a request came from.
metadata:
  author: imbue
  crystallized: true
  exempt-checks: size
  exempt-reason: awaiting-restructure
---

# Managing the workspace desktop

The user interacts with you (and the apps you build) through a desktop defined
in `system/apps/system_interface`: windows over a backdrop, a taskbar, and a
launcher. Your chat is one window; every other window is a page of some app: a
terminal, the Screen (the streamed Linux desktop the browser runs on), a folder in
Files, another chat, an app you built.

`uv run --no-sync workspace-layout` is the agent-facing command. Use it whenever you want
to surface, inspect, or arrange windows. Do not hand-edit the shell's state
files.

> **Where the command comes from:** `workspace-layout` is the console script of
> the `system/libs/workspace_layout` library, installed in the repo root's venv.
> It is **NOT** inside this skill's folder. Every command below is written as
> `uv run --no-sync workspace-layout ...`, run from the repo root
> (`/home/user/workspace`), which is the cwd for all commands in this repo. Keep the
> `--no-sync`: without it every call first checks, and can start, a sync of the venv.

## Contents

- The vocabulary (read this first)
- Which client an op targets
- Popped-out windows
- Naming a window
- The verbs you'll use 95% of the time
- Arranging windows
- Shortcuts and the wallpaper
- Inspecting state
- What is not here, and what to use instead
- Ops answer at once
- Exit codes
- When NOT to use this skill

## The vocabulary (read this first)

| Word | Meaning |
|---|---|
| **desktop** | A named, shared collection of windows and shortcuts over a wallpaper. Everyone sees the same desktops and the same windows on them. |
| **window** | One page of one app on one desktop: the app, the path under the app's origin the page is at (`chat` at `/?chat=<id>`, `terminal` at `/?session=<name>`, `files` at `/home/user/workspace/data/notes/`), and the title the page last reported. Named by an id, `win-<hex>`. |
| **placement** | Where one *client* keeps one window on its screen: its frame, whether it is snapped, maximized, or fullscreen (filling the whole viewport, taskbar and title bar gone), whether it is minimized. Per client, never shared. |
| **client** | One person's view of the workspace in one browser (its windows share it): two people signed in on the same browser are two clients. Each client has one active desktop and its own placements of every desktop. |
| **launch path** | A way an app declares for opening a new page of itself, with optional parameters. A GET launch path is the page itself with the parameters as its query (`files` declares `new` at `/home/user/workspace/` with a `path` parameter); a POST launch path is posted the parameters by the shell and answers the page to open (`terminal` declares `new` at `/new`; `screen` declares `browser` at `/launch/browser`; `chat` declares `new`, `send`, and `draft` at `/api/chats/intake`). An app that declares none offers `open` at `/`. |
| **shortcut** | An icon on a desktop's backdrop that runs one app's launch path, in `focus` mode (raise the app's most recent window, opening one only when it has none) or `new` mode (always open one). |
| **popped-out window** | A window the user dragged out of the desktop into its own Imbue Studio window (or opened there from the window menu). The desktop draws nothing where the window was; its taskbar entry stays, marked as popped out. Per client, like a placement. |

**Shared vs per client.** Desktops, their windows, their shortcuts, and their
wallpaper are shared: an `open` or a `close` is seen by everyone. Placements
(`focus`, `place`, `minimize`, `maximize`, `restore`) and which desktop is
active belong to one client.

## Which client an op targets

Every op targets exactly one client. With no `--client`, that is the client
that most recently messaged you while it is connected, else the one connected
client if it is the same user's (a user who messaged you from a phone's browser
tab and carried on in its home-screen app is on that client now; a visitor's
screen is not the owner's), else the client that messaged you though it has
gone. When none of those settles it (several clients, an agent nobody messaged),
the op is refused with the connected clients listed; pass `--client <id>` (from
`context`). Ops are never applied to every client at once.

- **An op with no `--desktop` edits the client's active desktop.** That is what
  you want nearly always; just run the op.
- **Pass `--desktop <name>` to edit a different desktop.** The op edits that
  desktop and switches the client to it, so the user sees what you arranged.
- **`context` tells you which client asked**: every known client with its
  active desktop, connection state, and last few messages. The client that
  most recently messaged you is almost always the requester.
- **`load <desktop>` switches a client onto a desktop** without changing anything
  else (`load "Research"`).
- **`open` is the one op that works with nobody to target**: with no client
  settled, the window is still written on the desktop (`--desktop`, else the
  first), unplaced, so every client sees it minimized in the taskbar. Pass
  `--minimized` to any `open` you make for your own use (a terminal, or the Screen you
  are driving): the window then lands out of the way of what the user is doing, and a
  window already there is left as they placed it.
- **`open --beside` puts what you opened next to what the user is reading** --
  the opposite of `--minimized`, and passing both is refused. Bare it pairs with
  your own chat; name a window to pair with something else. The new window takes
  half the backdrop's width beside it, at its height and its place down the
  screen. The window it pairs with is disturbed as little as the room allows: it
  is left exactly where it is when either side of it has the space, nudged across
  by the least that opens the space when neither does, and resized only when it
  is over half the backdrop wide.
  Reach for it whenever you have made something for the user to look at.

## Popped-out windows

A window the user popped out into its own Imbue Studio window is an
arrangement they made on purpose, so the ops that would put it back on the
desktop do not do it quietly.

**Spotting one.** `desktops` and `list` give every client a `popped_out` list:
each entry is `{window_id, desktop_id, is_ghost_hidden}` (`is_ghost_hidden`:
the placement is also minimized, which changes nothing on screen). It is judged per
client: another client may have the same window on its desktop.

**What each op does with one** (for the target client, while it is connected;
a client with no window open has no pop-out on screen, only a record, and every
op applies to it as usual):

| Op | On a popped-out window |
|---|---|
| `minimize`, `restore`, `maximize`, `place` | Refused, changing nothing (not even the `--desktop` switch), with exit code `4`. With `--force` the window comes back onto its own desktop (`minimize` puts it there minimized) and its own window closes; the client's desktop window stays on the desktop it shows. |
| `focus`, and an `open` that finds the window at the path | Raise its own window; it stays popped out, and the client stays on its desktop. |
| `open --beside <it>` (bare `--beside` too, when your chat is the one popped out) | The new window opens where a plain `open` puts it, not paired, and the summary says why. `--force` brings the partner back and pairs the two. |
| `show` | Raises its own window (and may point it at the path), as it always has. |
| `refresh`, `navigate`, `close`, `load`, shortcuts, the wallpaper | Never refused. `refresh` reloads its page; `navigate` moves its page; `close` closes the window for everyone, its own window included. |

Every mutating verb accepts `--force`; it is ignored where nothing can be
refused. A forced op that brought a window back says `(brought back from its
own window)`; a `focus` or `open` that raised one says `(raised in its own
window ...)`.

**When an op is refused**: pass `--force` only when the user asked for exactly
that change to that window ("put the terminal on the left half" while it is
popped out). Otherwise leave it, and tell the user the window is in its own
window and how to bring it back if they want to: close its own window (the
close control in its bar), or choose "Bring back to desktop" on its taskbar
entry.

**A client with only pop-outs open.** When the user closed the main Imbue
Studio window and kept a popped-out one, the client is still connected: ops
target it and its pop-outs refuse as above. An `open`, `focus`, or `show` that
puts a window on its desktop is stored for when the main window reopens, and
the summary notes `client <id> has no desktop window open`.

## Naming a window

A window argument is one of:

- a **window id** (`win-0123456789abcdef`), from `desktops` or printed by the
  `open` that made it;
- **`self`**, your own chat's window (the chat app's window whose path carries
  `$MINDS_CHAT_ID`, or `$MNGR_AGENT_ID` for an agent that is its own chat);
- **`pinned`**, your app's pinned window on the target client's active desktop
  (the chat's root window, which the avatar opens): `navigate pinned /?chat=<id>`
  shows a chat there for that client;
- an **app name** (`files`, `screen`), that app's most recently focused window
  on the target client's active desktop.

## The verbs you'll use 95% of the time

| Goal | Command |
|---|---|
| See which client asked for something | `uv run --no-sync workspace-layout context` |
| List every desktop, its windows (id, app, path, title), and every client | `uv run --no-sync workspace-layout desktops` |
| List every app with its link, launch paths and windows | `uv run --no-sync workspace-layout list` |
| Switch a client onto a desktop | `uv run --no-sync workspace-layout load <desktop> [--client <id>]` |
| Open an app (at its default launch path) | `uv run --no-sync workspace-layout open terminal` |
| Open a specific page of an app | `uv run --no-sync workspace-layout open files --path /home/user/workspace/data/notes/` |
| Open a page with launch parameters | `uv run --no-sync workspace-layout open terminal --launch new --param workdir=/data` |
| Open a web page in the browser on the Screen | `uv run --no-sync workspace-layout open https://example.com` (the Screen's `browser` launch path: Chromium starts if it is not running and the page opens as a tab in front) |
| Bring a window to the front | `uv run --no-sync workspace-layout focus <window>` |
| Put a page on screen, raising a window already showing it rather than opening another | `uv run --no-sync workspace-layout show files --path /home/user/workspace/data/notes/ [--showing <other path> ...] [--repoint <page> ...]` (prints the window's id; `--repoint` names the pages whose on-screen window may be pointed at the path, and without it no window is pointed elsewhere) |
| Close a window | `uv run --no-sync workspace-layout close <window>` (a terminal's session is ended by its app once no window shows it; the Screen and the browser on it run on; refused for a pinned window, which is never closed: `minimize` it instead) |

**Every mutating op here changes what the user is looking at, live.** There is
no staging area: `open` puts a window on their screen the moment it returns, and
`close` / `place` / `focus` / `navigate` / `refresh` rearrange the desktop under
their hands. So treat `open` as *the act of showing them something*, not as
setup -- finish whatever you wanted to check privately before you call it, and
never tell the user to open a window you already opened. (`context`, `desktops`,
and `list` are the read-only ones; they change nothing.)

`open` prints the window's id (the new one's, or the focused one's) to **stdout**
so you can name it in later ops. It opens the window at `--path`, or at a launch path (`--launch <id>` with
`--param name=value` for its parameters; with neither, the app's default launch
path). A window of the app already at that path is focused rather than
duplicated; pass `--if-present new` to open another. The window lands on the
target client's active desktop (or `--desktop`), on top of that client's stack.

Some paths worth knowing: your own chat is `show chat --path
"/?chat=${MINDS_CHAT_ID:-$MNGR_AGENT_ID}" --showing
"/${MINDS_CHAT_ID:-$MNGR_AGENT_ID}" --repoint /`, which shows it in the chat's
pinned window (an `open` at that path would open a second chat window, since the
pinned window stays at `/`); a folder is `open files --path
/home/user/workspace/data/notes/` (the Files app serves the filesystem root
and opens at the workspace folder, so the path is absolute; the `path` launch
parameter, `open files --param path=/home/user/workspace/data/notes/`, lands in
the same folder but as a window at `/home/user/workspace/?path=...`, and a
window is focused only when its path matches exactly, so use one form per
folder); the Screen is `open screen` (one window of it; `--if-present new` opens a
second view of the same Screen) and the browser on it `open screen --launch browser
--param url=https://example.com`; a terminal is `open terminal --path
"/?session=<name>"`.

## Arranging windows

All of these take the same `--client` and `--desktop` as `open`. They edit the
target client's placements only:

| Goal | Command |
|---|---|
| Snap a window to a half of the screen, maximize it, or fill the viewport with it | `uv run --no-sync workspace-layout place <window> --state snapped-left\|snapped-right\|maximized\|fullscreen` (`fullscreen` covers the taskbar and hides the title bar; the user leaves it from the strip at the top edge, and `restore` or another `place` brings it back; the Screen's window is the usual one to fill the viewport with) |
| Put a window at an exact frame (fractions of the backdrop) | `uv run --no-sync workspace-layout place <window> --frame 0.05,0.05,0.6,0.7` |
| Minimize / restore / maximize | `uv run --no-sync workspace-layout minimize <window>` / `restore <window>` / `maximize <window>` |
| Point a window at another path under its app | `uv run --no-sync workspace-layout navigate <window> /other/path` |
| Reload one window's page, or every page of an app | `uv run --no-sync workspace-layout refresh <window>` / `refresh --app <name>` |

`maximize` and `place --state` are refused (exit code `1`, changing nothing,
`--force` or not) for a window whose app declares `can_maximize = false` in its
manifest's `[window]` table (a small companion panel, the onboarding checklist
for one): such a window is never snapped, maximized, or made fullscreen. Give
it a `--frame` instead.

A window whose app declares `fits_content_height = true` takes the height its
page says its content needs. `place --frame` still moves it, but the height it
gives lasts only until the shell next fits the window to its page; a height the
user sets by resizing the window is kept until the page's content changes.

`navigate` and `refresh` reach the page itself: `navigate` sets the window's
path as if its page had reported it (the client's page follows), and `refresh`
reloads the page (on the target client, or on every client for `--app`). On a
window whose `scope` is `independent` (the chat's pinned root window: each
viewer keeps their own path there), `navigate` moves the target client's page
alone and leaves every other client where it was.

The most common natural request, "put a terminal next to my chat", is one op:

```bash
uv run --no-sync workspace-layout open terminal --beside
```

Two `place`s put two windows that are both already open on the halves:

```bash
uv run --no-sync workspace-layout place self --state snapped-left
uv run --no-sync workspace-layout place "$(uv run --no-sync workspace-layout open terminal)" --state snapped-right
```

## Shortcuts and the wallpaper

Each desktop's backdrop carries **shortcuts**: one per (app, launch path), in
grid cells. A new desktop is seeded with the shortcuts of every app: each
`default_shortcut` its manifest declares (one table, or several as
`[[default_shortcut]]`; each may be a launch path that takes typed text), or,
when it declares none and a program runs it, its first launch path taking no
text (its first of all when every one takes text), focusing.
An app that registers after a desktop was made (one you just built included)
has its shortcuts added to every desktop once: there is no need to add them by
hand, and one taken off after that stays off. A shortcut of an app that is no
longer registered (one a release retired) is taken off every desktop. The user
can also add or remove one of an app's own shortcuts by right-clicking its row
in the launcher, or the app's first one from the taskbar.

```bash
# The target client's active desktop's shortcuts: app, launch path, mode, cell.
uv run --no-sync workspace-layout shortcuts

# Add the docs app's "open" to Research's backdrop, always opening anew, in column 2 row 0.
uv run --no-sync workspace-layout shortcut set docs open --mode new --cell 2,0 --desktop "Research"

# Move it, or take it off.
uv run --no-sync workspace-layout shortcut move docs open --cell 3,0 --desktop "Research"
uv run --no-sync workspace-layout shortcut remove docs open --desktop "Research"

# The wallpaper: a bundled image (GET /api/wallpapers lists the ones that ship -- just `arcs` today), a
# file under data/.apps/system_interface/wallpapers/, or none.
uv run --no-sync workspace-layout wallpaper bundled arcs --desktop "Research"
uv run --no-sync workspace-layout wallpaper none
```

`--desktop` switches the target client onto that desktop for every op, `shortcuts`
included, so to look at another desktop's shortcuts without moving anyone, read them
off `desktops`, which lists every desktop's shortcuts.

`shortcut set` refuses an app or launch path the registry does not declare.
Creating, renaming, reordering, or deleting a *desktop itself* has no
`workspace-layout` subcommand: it is the taskbar's overview (the four-squares
button) or the backdrop's context menu, or the shell's REST routes
(`POST /api/desktops` with `{"name"}`, `POST /api/desktops/<id>/settings` with
`{"name"}`, `POST /api/desktops/order`, `POST /api/desktops/<id>/delete`), which
the `system_interface` README documents. A desktop created through the route
by a visitor is theirs (its `owner`); the owner's carry none.

## Inspecting state

`desktops` prints every desktop with its windows (`id`, `app`, `path`, `title`;
`is_pinned`: the app's pinned window, present on every desktop
and never closed; `scope`: `linked`, or `independent` for a window whose path
is each client's own, in which case the listed `path` is the shared home path
and `client_paths` says where each client's page is, by client id) and shortcuts,
and every client with its `active_desktop`,
`is_connected`, `shown` (the windows of its active desktop it has not
minimized), `popped_out` (the windows it popped out into their own
windows, on any desktop; see "Popped-out windows"), and `shown_history` (what
its phone layout showed, most recent last: window ids, and `home` for the home
grid; a phone places the windows it shows minimized, so its `shown` is usually
empty and the last entry here is what is on its screen). `list` prints every app with the `link` to write for it, its launch paths, whether it is
running, and where its windows are, plus the same desktops and clients. Both
print JSON.

When the user names a window by its title, find its id with `desktops` (the
row whose `title` matches) rather than guessing.

## What is not here, and what to use instead

The shell knows windows and pages, not what backs them. What an app's page
stands for (a chat's agent, a terminal's tmux session, the Screen's programs) is
the app's own to name, stop, or end:

| Goal | Where it lives |
|---|---|
| Retitle a chat / a terminal | the chat's own route: `POST <chat url>/api/chats/<id>/rename`; the terminal offers no rename route yet |
| Stop or start what backs a page | the app's own route (the chat's stop route; the Screen service's `POST /browsers/<name>/stop` and `.../start` for the browser) |
| End a chat | the chat's own destroy route; closing a chat window ends nothing |
| End a terminal | `close` its last window: the terminal deletes a session no window shows |
| End the browser | it runs on the Screen until the user quits it from inside, `POST /browsers/<name>/stop` ends it (profile and tabs kept), or the Screen is quit; closing the Screen's window ends nothing |
| Open another chat | the chat root page (`open chat`), or `show chat --path "/?chat=<id>" --showing "/<id>" --repoint /` to show it in the pinned chat window |
| Drive the Screen (the workspace's one streamed Linux desktop, the `screen` app) | the `screen` command (`uv run --no-sync screen run|windows|activate|shot|control ...`), never the layout ops: its window shows the desktop, and `open screen` is one window of it; the stack never stops when its window closes |

`workspace-layout` refuses the old tabbed-shell verbs (`split`, `move`, `rename`,
`delete`, `stop`, `start`, `replace-url`, `inspect`, `where`, `views`) and the
old `app:`, `chat:`, `chat-terminal:`, `terminal:`, `service:`, `url:`, and
`subagent:` spellings with the verb or form to use instead.

## Ops answer at once

The shell edits the files itself and answers with the result, so every op
returns as soon as the file is written; a connected window shows it within a
redraw. Ops print a one-line description on **stderr** (`opened window
win-... (terminal at /?session=terminal-3) on desktop home for client ...`, `placed window ...
as snapped-left ...`); `refresh` prints `(sent refresh to client <id>)`.

**stdout** is reserved for machine-readable output: the id of the window
`open` or `show` put on screen, the structured output of the read commands, and the desktop's
shortcuts as they stand after a `shortcut set`, `shortcut move`, or
`shortcut remove`.

## Exit codes

- `0` ok (including no-op successes)
- `1` error (the specific reason is in stderr, including "could not tell
  which client this op is for", for which you pass `--client <id>` from
  `context`, and a window that no desktop holds)
- `3` the shell cannot do it right now (a 409 or a 503: a save in flight, an
  app still starting up): retry after a short backoff, or tell the user
- `4` the window is popped out into its own window and the op would bring it
  back (a 423): pass `--force` if the user asked for exactly this, else tell
  the user (see "Popped-out windows"); retrying changes nothing

## When NOT to use this skill

- **Building a brand-new app.** Use `build-app` to scaffold it first; it
  ends with a `workspace-layout open` call to surface the new window.
- **Persisting layout state.** The frontend auto-saves every gesture.
