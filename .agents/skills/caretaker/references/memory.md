# What the user told you about a problem

Every run is a new agent that has nothing of the earlier runs, so what the user
told you about a problem is lost unless it is saved. The workspace's memory
keeps it: notes in `/home/user/workspace/data/memories/`, one file per note,
indexed by `MEMORY.md` there, which every chat in the workspace reads.

## Contents

- Before you raise a problem
- When the user explains or waves off a problem

## Before you raise a problem

Read `data/memories/MEMORY.md`, and open each note whose line is about one of
the briefing's `problems`, `known_problems` or `weekly_note` entries: the same
app, routine or service, the disk, or the same errors or stopped processes. A
note says what the user told you and when.

- **It stands as the note says, or has eased:** leave it out of your message.
  For one of the `problems` or `known_problems`, also record it `dismissed`
  with the command in step 2 of the next section, so the check stays quiet
  about it too. The note stays as it is.
- **It is worse than when they told you** (less room left than the note says,
  a routine that now never runs at all): raise it, and say what they told you
  and what has changed since ("You told me this disk is shared with your
  computer. It is now down to 1 GB, so your apps may soon fail to save.").

Never repair or change something the user told you to leave alone.

On a night that only asks (the reason is `UNANSWERED_PROBLEM`) where every
problem is one the user already explained and is no worse, send the
`UNANSWERED_REMINDER` message instead.

## When the user explains or waves off a problem

They tell you it is expected, no problem, theirs to deal with, or to stop
telling them about it. Before you reply:

1. **Save a note** of what they said, in their words where you can, with
   today's date and the problem's `key` from the briefing (`disk`,
   `routine:<id>`, `service:<program>`). When a note on that problem exists,
   change it instead of adding a second. On Claude, your built-in memory saves
   into that folder. On any other harness, read
   `references/saving-memory-on-other-harnesses.md` and save the note as it
   says.
2. **Record it** so the nightly check stays quiet about it until it gets
   worse, and a yes leaves it alone:

   ```bash
   uv run --no-sync caretaker finding <key> dismissed
   ```

   A command that says no finding is recorded under that key means the problem
   is a `weekly_note` entry, which has no record, or is already gone: the note
   is enough.

Then reply in a sentence or two: you will leave it be, and you will tell them
if it gets worse. For the disk, also say the level you warn at and that they
can change it by right-clicking the resource gauge in the taskbar and choosing
"Resource gauge settings...".
