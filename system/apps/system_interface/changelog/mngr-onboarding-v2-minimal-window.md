An app's manifest may declare window settings in a `[window]` table, each on its own:

- `title_bar = "compact"`: the title bar draws the app's icon and title at the left, then the window controls, with no window menu, Refresh, "Chat about this app", or Share. Under the standard theme it has no rule under it and keeps the surface colour whether or not the window is focused, and the same colour is laid under the app's page. The window may shrink to 200 by 120 (the new `--desk-compact-window-min-width` and `--desk-compact-window-min-height` tokens) rather than 320 by 240.

- `can_maximize = false`: the window is never maximized, snapped, or made fullscreen. It has no maximize control, a double click on its bar does nothing, a drag to a screen edge ends as a move, and its menus offer no Maximize, Move and resize, or Fullscreen. The shell refuses the `maximize` op and `place` with a state (a 400), and a `show` launch laying two windows out side by side leaves such a window where it stands. A window stored in another state before its app declared the setting draws Restore in the maximize slot.

The app object the inventory and `apps_updated` carry gains `window` (`{title_bar, can_maximize}`), and each window's root carries `data-title-bar`.
