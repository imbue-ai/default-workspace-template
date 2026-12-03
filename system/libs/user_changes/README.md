# user-changes

The plain-English description of each change an agent makes in the workspace, kept as a git note on the commit
(on `refs/notes/user-changes`, or the ref `USER_CHANGES_NOTES_REF` names), and the `user-changes` command agents
write them with right after committing. The Changes app, shipped separately once notes have built up, reads them.

- `notes.py`: the note format and reading and writing notes on the ref.
- `apps.py`: the apps and skills a change can be listed under, and which one a changed file belongs to.
- `history.py`: which commits count, and where a commit with no note is listed.
- `requester.py`: who asked for a change, from the chat's own record of who sent each message.
- `cli.py`: the `user-changes` command.
