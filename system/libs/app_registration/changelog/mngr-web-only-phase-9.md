- `machine` is a reserved name: `forward_port.py`, `register` and `remove` refuse it, so no app can register or remove a row under it.

- New `register_machine_origin(path, url)` and `remove_machine_origin(path)` write and remove the one row of that name, the machine origin: an internal row that keeps its label across calls. The workspace's boot is their caller.

- `forward_port.py` copies a manifest's `chat_message_path` onto the app's registry row, and clears it off the row of a manifest that no longer declares it.
