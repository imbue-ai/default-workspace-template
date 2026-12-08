`migrate-workspace` brings more of the old workspace across, and less of what belongs to its own runs:

- Deleted chats are read from the archive's preservation manifest, counted in the inventory, and copied whole so `find-transcripts` reads them here; they are recreated as chats only when the user asks for one.

- The new `register_accounts.py` gives each brought-over account folder its row in the chat app's account index, so the accounts are listed and the chat app's next start does not remove them with their chats' session files.

- The data copy leaves the old workspace's update and migration scratch, its background-task records and its step records behind, and the worker closes the leases its flows still held.

- Hidden folders in the old home are inventoried with the others, and each registered app is verified on this release with `app-install verify`.

- Every app comes over registered with `app-install`, as an update leaves none behind. One the old workspace had switched off now runs on demand, and one with no `app.toml` gets one and is added on its old port. An app the worker cannot register is a question to the lead, not a summary item.
