# What `desktops` and `list` print

Both print JSON.

**`desktops`** prints every desktop with its windows, and every client. It
lists no shortcuts: those are a person's, read with `shortcuts`
(`shortcuts-and-wallpaper.md`).

Each window has:

- `id`, `app`, `path`, `title`;
- `is_pinned`: the app's pinned window, present on every desktop and never
  closed;
- `scope`: `linked`, or `independent` for a window whose path is each client's
  own. For an independent window the listed `path` is the shared home path, and
  `client_paths` says where each client's page is, by client id.

Each client has:

- `active_desktop` and `is_connected`;
- `shown`: the windows of its active desktop it has not minimized;
- `popped_out`: the windows it popped out into their own windows, on any
  desktop (each entry is described in `popped-out-windows.md`);
- `shown_history`: what its phone layout showed, most recent last: window ids,
  and `home` for the home grid. A phone places the windows it shows minimized,
  so its `shown` is usually empty and the last entry here is what is on its
  screen.

**`list`** prints every app with the `link` to write for it, its launch paths,
whether it is running, and where its windows are, plus the same desktops and
clients.
