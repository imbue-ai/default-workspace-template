An app whose manifest declares `window_chrome = "minimal"` opens its windows in a minimal chrome, a small panel's frame:

- The title bar draws the app's icon and title at the left, then minimize and close, in the order the theme sets those slots. It has no window menu, Refresh, "Chat about this app", Share, or maximize, no rule under it, and keeps the surface colour whether or not the window is focused. The same colour is laid under the app's page, so the bar runs on into the body.

- The window is never maximized, snapped, or made fullscreen by the person: a double click on its bar does nothing, a drag to a screen edge offers no snap and ends as a move, its taskbar entry's menu has no Maximize, and the window menu a long press opens has no Move and resize or Fullscreen. An agent's layout op can still maximize or place it.

- It still moves and resizes, and may shrink to 200 by 120 (the new `--desk-minimal-window-min-width` and `--desk-minimal-window-min-height` tokens) rather than the standard 320 by 240.

The app object the inventory and `apps_updated` carry gains `window_chrome`, and each window's root carries `data-window-chrome`.
