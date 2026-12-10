---
name: manage-desktop
description: Opens, arranges and closes windows on the user's desktop (open an app or a page, show a page, focus, place, minimize, maximize, close, navigate, refresh), switches or reads desktops, edits a desktop's shortcuts or wallpaper, and works out which screen a request came from. Use whenever something should appear on, move on, or leave the user's screen. Not for building a new app (build-app) or driving the programs on the Screen (use-screen).
metadata:
  author: imbue
  crystallized: true
---

# Managing the workspace desktop

The user works with you on a desktop served by `system/apps/system_interface`:
windows over a backdrop, a taskbar, and a launcher. Your chat is one window;
every other window is a page of some app: a terminal, the Screen (the streamed
Linux desktop the browser runs on), a folder in Files, another chat, an app you
built.

`uv run --no-sync workspace-layout`, the console script of
`system/libs/workspace_layout` in the root venv (not in this skill's folder),
surfaces, inspects and arranges windows. Run it from the repo root
(`/home/user/workspace`), and keep the `--no-sync`: without it every call first
checks, and can start, a sync of the venv.

## Standing instructions

- **Every mutating op changes what the user is looking at, live.** `open` puts
  a window on their screen the moment it returns, and `close`, `place`,
  `focus`, `navigate` and `refresh` rearrange the desktop under their hands.
  Treat `open` as showing them something: check privately first, and never tell
  the user to open a window you already opened. `context`, `desktops` and
  `list` are read-only.
- **Open what you use yourself with `--minimized`** (a terminal, the Screen you
  are driving): it lands in the taskbar, out of their way, and a window already
  there is left as they placed it.
- **Open what you made for the user with `--beside`**, next to what they are
  reading.
- **Never hand-edit the shell's state files**, and never save a layout: the
  frontend saves every gesture itself.
- **A window the user named by its title** is found with `desktops` (the row
  whose `title` matches), never guessed.
- **A popped-out window is the user's arrangement.** An op that would bring it
  back is refused with exit code `4`; pass `--force` only when the user asked
  for exactly that change to that window.

## Contents

- The vocabulary
- Which client an op targets
- Naming a window
- Opening and showing
- Arranging windows
- Reading the desktop
- Output and exit codes
- When not to use this skill

## The vocabulary

| Word | Meaning |
|---|---|
| **desktop** | A named, shared collection of windows and shortcuts over a wallpaper. Everyone sees the same desktops and the same windows on them. |
| **window** | One page of one app on one desktop: the app, the path under the app's origin the page is at (`chat` at `/?chat=<id>`, `terminal` at `/?session=<name>`, `files` at `/home/user/workspace/data/notes/`), and the title the page last reported. Named by an id, `win-<hex>`. |
| **placement** | Where one client keeps one window: its frame, whether it is snapped, maximized, or fullscreen (filling the whole viewport, taskbar and title bar gone), whether it is minimized. Per client, never shared. |
| **client** | One person's view of the workspace in one browser (its windows share it): two people signed in on the same browser are two clients. Each has one active desktop and its own placements on every desktop. |
| **launch path** | A way an app declares for opening a new page of itself, with optional parameters: a GET one is the page itself with the parameters as its query (`files`' `new`, with a `path` parameter); a POST one is posted the parameters by the shell and answers the page to open (`terminal`'s `new`, `screen`'s `browser`, `chat`'s `new`, `send` and `draft`). An app that declares none offers `open` at `/`. |
| **popped-out window** | A window the user moved out of the desktop into its own Imbue Studio window. Its taskbar entry stays, marked as popped out. Per client, like a placement. |

**Shared vs per client.** Desktops, their windows, their shortcuts and their
wallpaper are shared: an `open` or a `close` is seen by everyone. Placements
(`focus`, `place`, `minimize`, `maximize`, `restore`) and which desktop is
active belong to one client.

## Which client an op targets

Every op targets exactly one client, never every client at once. With no
`--client`, that is the client that most recently messaged you while it is
connected; else the one connected client, if it is the same user's (a user who
messaged you from a phone's browser tab and carried on in its home-screen app
is on that client now; a visitor's screen is not the owner's); else the client
that messaged you though it has gone. When none of those settles it (several
clients, an agent nobody messaged), the op is refused with the connected
clients listed: pass `--client <id>`.

- **`context` tells you which client asked**: every known client with its
  active desktop, connection state and last few messages.
- **An op with no `--desktop` edits the client's active desktop**, which is
  nearly always what you want.
- **`--desktop <name>` edits another desktop** and switches the client to it, so
  the user sees what you arranged. **`load <desktop>`** switches a client onto a
  desktop without changing anything else (`load "Research"`).
- **`open` is the one op that works with nobody to target**: with no client
  settled, the window is still written on the desktop (`--desktop`, else the
  first), unplaced, so every client sees it minimized in the taskbar.

## Naming a window

A window argument is one of:

- a **window id** (`win-0123456789abcdef`), from `desktops` or printed by the
  `open` that made it;
- **`self`**, your own chat's window (the chat app's window whose path carries
  `$MINDS_CHAT_ID`, or `$MNGR_AGENT_ID` for an agent that is its own chat);
- **`pinned`**, your app's pinned window on the target client's active desktop
  (the chat's root window, which the avatar opens): `navigate pinned
  /?chat=<id>` shows a chat there for that client;
- an **app name** (`files`, `screen`): that app's most recently focused window
  on the target client's active desktop.

## Opening and showing

| Goal | Command |
|---|---|
| Open an app at its default launch path | `uv run --no-sync workspace-layout open terminal` |
| Open a specific page of an app | `uv run --no-sync workspace-layout open files --path /home/user/workspace/data/notes/` |
| Open a page with launch parameters | `uv run --no-sync workspace-layout open terminal --launch new --param workdir=/data` |
| Open a web page in the browser on the Screen | `uv run --no-sync workspace-layout open https://example.com` (the Screen's `browser` launch path: Chromium starts if it is not running and the page opens as a tab in front) |
| Put a page on screen, raising a window already showing it rather than opening another | `uv run --no-sync workspace-layout show files --path /home/user/workspace/data/notes/ [--showing <other path> ...] [--repoint <page> ...]` (`--repoint` names the pages whose on-screen window may be pointed at the path; without it no window is pointed elsewhere) |
| Bring a window to the front | `uv run --no-sync workspace-layout focus <window>` |
| Close a window | `uv run --no-sync workspace-layout close <window>` (refused for a pinned window, which is never closed: `minimize` it instead) |

`open` opens the window at `--path`, or at a launch path (`--launch <id>` with
`--param name=value` for its parameters; with neither, the app's default launch
path). A window of the app already at that path is focused rather than
duplicated; pass `--if-present new` to open another. The window lands on the
target client's active desktop (or `--desktop`), on top of that client's stack.

`open --beside` pairs the new window with your own chat, or with a window you
name: it takes half the backdrop's width beside that window, at its height,
moving it as little as the room allows and resizing it only when it is over
half the backdrop wide. `--beside` and `--minimized` together
are refused.

Pages worth knowing:

- **Your own chat**: `show chat --path "/?chat=${MINDS_CHAT_ID:-$MNGR_AGENT_ID}" --showing "/${MINDS_CHAT_ID:-$MNGR_AGENT_ID}" --repoint /`
  shows it in the chat's pinned window. An `open` at that path would open a
  second chat window, since the pinned window stays at `/`.
- **A folder**: `open files --path /home/user/workspace/data/notes/` (Files
  serves the filesystem root, so the path is absolute). `--param path=...` lands
  in the same folder as a window at `/home/user/workspace/?path=...`, and a
  window is focused only when its path matches exactly, so use one form per
  folder.
- **Another chat**: `open chat` for the chat root page, or `show chat --path
  "/?chat=<id>" --showing "/<id>" --repoint /` to show it in the pinned window.
- **The Screen**: `open screen` (one window of it; `--if-present new` opens a
  second view of the same Screen). The browser on it: `open screen --launch
  browser --param url=https://example.com`.
- **A terminal**: `open terminal --path "/?session=<name>"`.

Closing a window ends nothing behind it except a terminal's session, which its
app ends once no window shows it; the Screen and the browser on it run on.
Before you stop, end, or retitle what backs a page (a chat, a terminal, the
browser), or drive the Screen's programs, read `references/what-backs-a-page.md`.

## Arranging windows

These take the same `--client` and `--desktop` as `open`, and edit the target
client's placements only:

| Goal | Command |
|---|---|
| Snap to a half, maximize, or fill the viewport | `uv run --no-sync workspace-layout place <window> --state snapped-left\|snapped-right\|maximized\|fullscreen` (`fullscreen`, usual for the Screen's window, hides the taskbar and title bar; the user leaves it from the strip at the top edge, you with `restore` or another `place`) |
| Put a window at an exact frame (fractions of the backdrop) | `uv run --no-sync workspace-layout place <window> --frame 0.05,0.05,0.6,0.7` |
| Minimize / restore / maximize | `uv run --no-sync workspace-layout minimize <window>` / `restore <window>` / `maximize <window>` |
| Point a window at another path under its app | `uv run --no-sync workspace-layout navigate <window> /other/path` |
| Reload one window's page, or every page of an app | `uv run --no-sync workspace-layout refresh <window>` / `refresh --app <name>` |

`maximize` and `place --state` are refused (exit code `1`, changing nothing,
`--force` or not) for a window whose app declares `can_maximize = false` in its
manifest's `[window]` table (a small companion panel, the onboarding checklist
for one): such a window is never snapped, maximized, or made fullscreen. Give
it a `--frame` instead.

A window whose app declares `fits_content_height = true` is drawn at the
height its page says its content needs. `place --frame` still moves it, but it
is drawn at its page's height, the frame's bottom edge kept, unless the user
has resized it; a height the user sets is kept until the page's content
changes.

`navigate` sets the window's path as if its page had reported it, and the
page follows; on a window whose `scope` is `independent` (the chat's pinned
root window) it moves the target client's page alone. `refresh` reloads the
page on the target client, or with `--app` on every client.

"Put a terminal next to my chat" is one op:

```bash
uv run --no-sync workspace-layout open terminal --beside
```

When an op is refused because the window is popped out (exit code `4`),
`desktops` lists the window under a client's `popped_out`, or an op's
description says `client <id> has no desktop window open`, read
`references/popped-out-windows.md` before you act on it.

## Reading the desktop

| Goal | Command |
|---|---|
| See which client asked | `uv run --no-sync workspace-layout context` |
| Every desktop, its windows (id, app, path, title) and shortcuts, and every client | `uv run --no-sync workspace-layout desktops` |
| Every app with its link, launch paths and windows | `uv run --no-sync workspace-layout list` |

To tell what is on a client's screen right now (a phone's `shown` is usually
empty), or when you need any field of their output beyond a window's id, app,
path and title, read `references/reading-state.md`.

To list, add, move or remove a desktop's shortcuts, set its wallpaper, or
create, rename, reorder or delete a desktop, read
`references/shortcuts-and-wallpaper.md`.

## Output and exit codes

Every op returns as soon as the shell has written the change, so there is
nothing to wait for; a connected window shows it within a redraw.

- **stdout** is machine-readable: the id of the window `open` or `show` put on
  screen (the new one's or the focused one's), so you can name it in later ops,
  and the JSON of the read commands.
- **stderr** carries a one-line description (`opened window win-... (terminal
  at /?session=terminal-3) on desktop home for client ...`, `placed window ...
  as snapped-left ...`; `refresh` prints `(sent refresh to client <id>)`).

| Code | Meaning | What to do |
|---|---|---|
| `0` | ok, including a no-op | Carry on. |
| `1` | error; the reason is on stderr | Fix the call. "could not tell which client this op is for": pass `--client <id>` from `context`. Also a window no desktop holds, and an old verb or spelling the tool retired (the message names its replacement). |
| `3` | the shell cannot do it right now (a save in flight, an app still starting up) | Retry after a short backoff, or tell the user. |
| `4` | the window is popped out and the op would bring it back | See `references/popped-out-windows.md`; retrying changes nothing. |

## When not to use this skill

- **Building a brand-new app.** `build-app` scaffolds it, and ends with the
  `workspace-layout open` that surfaces its window.
- **Driving the programs on the Screen.** The `use-screen` skill, and
  `use-browser` for the browser on it.
