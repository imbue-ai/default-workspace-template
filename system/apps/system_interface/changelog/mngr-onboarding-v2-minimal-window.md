An app's manifest may declare window settings in a `[window]` table, each on its own:

- `title_bar = "compact"`: the title bar draws the app's icon and title at the left, then the window controls, with no window menu, Refresh, "Chat about this app", or Share. Under the standard theme it has no rule under it, and its surface colour runs on under the app's page. The window may shrink to 200 by 120 (the new `--desk-compact-window-min-width` and `--desk-compact-window-min-height` tokens) rather than 320 by 240.

- `can_maximize = false`: the window is never maximized, snapped, or made fullscreen. It has no maximize control, a drag to a screen edge ends as a move, and the shell refuses the `maximize` op and `place` with a state. A window stored in another state before its app declared the setting draws Restore in the maximize slot.

The app object the inventory and `apps_updated` carry gains `window`, and each window's root carries `data-title-bar`.
