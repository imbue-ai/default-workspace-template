An app's manifest may declare window settings in a `[window]` table, each on its own:

- `title_bar = "compact"`: the title bar draws the app's icon (smaller) and title (semibold) at the left, then the window controls, in the order the theme sets those slots. It has no window menu, Refresh, "Chat about this app", or Share, no rule under it, and keeps the surface colour whether or not the window is focused. The same colour is laid under the app's page, so the bar runs on into the body. The window may shrink to 200 by 120 (the new `--desk-compact-window-min-width` and `--desk-compact-window-min-height` tokens) rather than the standard 320 by 240.

- `can_maximize = false`: no maximize control under either title bar, and the window is never maximized, snapped, or made fullscreen by the person. A double click on its bar does nothing, a drag to a screen edge offers no snap and ends as a move, its taskbar entry's menu has no Maximize, and its window menu has no Move and resize or Fullscreen. An agent's layout op can still maximize or place it, and the entry's Restore size brings it back.

The app object the inventory and `apps_updated` carry gains `window` (`{title_bar, can_maximize}`), and each window's root carries `data-title-bar`.
