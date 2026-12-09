`migrate-workspace` brings more of the old workspace across, and less of what belongs to its own runs:

- Deleted chats are read from the archive's preservation manifest, counted in the inventory, and copied whole so `find-transcripts` reads them here; they are recreated as chats only when the user asks for one.

- The new `register_accounts.py` gives each brought-over account folder its row in the chat app's account index, so the accounts are listed and the chat app's next start does not remove them with their chats' session files.

- The data copy leaves the old workspace's update and migration scratch, its background-task records and its step records behind, and the worker closes the leases its flows still held.

- Hidden folders in the old home are inventoried with the others.

- Once everything has come over, the migration runs an update's checks over the migrated creations, through `update-self`'s new way in for checking a migration: the impact analysis from the old workspace's release to this one, every app converted to a record (one that cannot be is a question to the lead), the suites, isolated boots, customization survival and the review gates. The summary tells the user what the move to this release brought.
