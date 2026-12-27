The shell wakes less while idle.

- Its file watches (the registry, the agents event file, the background-task marker tree, the keybindings snapshot, the update notice, the roster and the theme folders) are scheduled for changes only, so reading a watched folder no longer wakes the watch threads. The chat app lists every chat's marker folder each second, which woke the avatar's tree watch twice per chat per second.

- The server's idle loop wakes every five seconds instead of every half second. Nothing shuts this server down, and a stop signal still ends the process at once.
