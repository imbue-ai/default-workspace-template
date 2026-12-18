# Saving a note on a harness other than Claude

CLEANUP: remove this file and its pointer in `memory.md` once every harness's
own instructions tell it how to save to the workspace's memory folder
(default-workspace-template PR #1649, "Every harness saves to the shared memory
under one rule").

Your instructions say to only read the notes in
`/home/user/workspace/data/memories/` unless a skill you are following tells you
to save one there. This skill does: save what the user tells you about a
problem as a note there, since tomorrow's run is a new agent and those notes
are all it has of tonight.

1. Write the note as its own file, `data/memories/caretaker_<short_name>.md`:

   ```markdown
   ---
   name: caretaker_<short_name>
   description: <one line: the problem and what the user said about it>
   metadata:
     type: project
   ---

   <What the user said, in their words where you can, the problem's key from the briefing, and today's date.>
   ```

2. Add its line to `data/memories/MEMORY.md` by appending it:
   `- [<Title>](caretaker_<short_name>.md) — <one-line summary>`. Never write
   the whole index back from an earlier read: other chats add lines to it.

When a note on the same problem exists, change that note and its line in place
instead of adding a second.
