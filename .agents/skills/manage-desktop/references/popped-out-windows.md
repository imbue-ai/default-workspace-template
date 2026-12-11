# Popped-out windows

A window the user popped out into its own Imbue Studio window is an
arrangement they made on purpose, so the ops that would put it back on the
desktop do not do it quietly.

## Contents

- Spotting one
- What each op does with one
- When an op is refused
- A client with only pop-outs open

## Spotting one

`desktops` and `list` give every client a `popped_out` list: each entry is
`{window_id, desktop_id, is_ghost_hidden}` (`is_ghost_hidden`: the placement is
also minimized, which changes nothing on screen). It is judged per client:
another client may have the same window on its desktop.

## What each op does with one

For the target client, while it is connected. A client with no window open has
no pop-out on screen, only a record, and every op applies to it as usual.

| Op | On a popped-out window |
|---|---|
| `minimize`, `restore`, `maximize`, `place` | Refused, changing nothing (not even the `--desktop` switch), with exit code `4`. With `--force` the window comes back onto its own desktop (`minimize` puts it there minimized) and its own window closes; the client's desktop window stays on the desktop it shows. |
| `focus`, and an `open` that finds the window at the path | Raise its own window; it stays popped out, and the client stays on its desktop. |
| `open --beside <it>` (bare `--beside` too, when your chat is the one popped out) | The new window opens where a plain `open` puts it, not paired, and its description on stderr says why. `--force` brings the partner back and pairs the two. |
| `show` | Raises its own window (and may point it at the path). |
| `refresh`, `navigate`, `close`, `load`, shortcuts, the wallpaper | Never refused. `refresh` reloads its page; `navigate` moves its page; `close` closes the window for everyone, its own window included. |

Every mutating op accepts `--force`; it is ignored where nothing can be
refused. A forced op that brought a window back says `(brought back from its
own window)`; a `focus` or `open` that raised one says `(raised in its own
window ...)`.

## When an op is refused

Pass `--force` only when the user asked for exactly that change to that window
("put the terminal on the left half" while it is popped out); retrying without
it changes nothing. Otherwise leave it, and tell the user the window is in its
own window and how to bring it back if they want to: close its own window (the
close control in its bar), or choose "Bring back to desktop" on its taskbar
entry.

## A client with only pop-outs open

When the user closed the main Imbue Studio window and kept a popped-out one,
the client is still connected: ops target it and its pop-outs refuse as above.
An `open`, `focus`, or `show` that puts a window on its desktop is stored for
when the main window reopens, and the op's description on stderr notes
`client <id> has no desktop window open`.
