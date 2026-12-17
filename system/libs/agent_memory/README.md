# agent_memory

The agent's memory: the notes in `data/memories/` (the folder every harness's agent
saves memories to), the record of every change an agent made to them, with undo, and
the user's own edits. It is meant for the chat app, to record the agents' changes and
show each as a card, and for the Memory app (`system/apps/memory/`), to list and edit
every note: separate processes that go through this library only.

## The folder

One markdown file per note, with YAML frontmatter (`name`, `description`,
`metadata.type`), plus `MEMORY.md`, the index each agent loads, with one
`- [Title](file.md) — summary` line per note. Only `*.md` files directly in the folder
count; hidden files and `README.md` are not notes, and neither is an index line
pointing at `README.md`. An index line may put `—`, `–`, `-` or `:` before its summary;
lines the library writes use `—`. A list item in the index that points at no file is a
note written straight into the index; `convert_loose_lines()`, which every write through
the library runs first, gives it a file of its own, so every memory has one. Headings and other lines are left as they are.

A note keeps a `metadata.type` this library does not know. A note without a
`description` takes its summary from its index line. A file that is not valid UTF-8 is
listed (read with replacement characters) but refused on save, since saving would
destroy its bytes.

## The state

Under `data/.apps/memory/`, written only through this library:

| File | What it holds |
| --- | --- |
| `last_seen.json` | The folder as last seen: what an agent's change is worked out against. It never holds a note written straight into the index. |
| `changes/<id>.json` | One change record per note per turn (the newest 1000). |
| `removals.json` | The notes the user removed (the last 90 days). |
| `conversions.json` | Each note written straight into the index that was given a file: the id it was listed under and the note it became (the last 90 days, while that note is there). |
| `lock` | The file lock every call holds. |

## API

- `agent_memory.folder.MemoryFolder(paths=...)`: the one way in. Every method holds the
  lock, reads included.
  - Finding changes: `adopt()` converts the notes written straight into the index, then
    takes the folder as it is (and so does the first write when there is no
    `last_seen.json`, or one that does not parse); `pending()` names
    the note files that differ from the last-seen copy (`None`: the index's other
    lines); `record(note_file, place)` works that note's difference out again under the
    lock and records it, moving the last-seen copy past that note only. Writes to one
    note in one chat turn fold into one record; a change with no chat never folds.
  - `convert_loose_lines()`: gives every note written straight into the index a file of
    its own (its words as the description and the body, no type, a title of at most 60
    characters cut at a word boundary) and replaces its line in place, indented as it
    was, with a pointer line whose summary is its words. Records that already hold a
    converted line become its new note's; the last-seen copy never held the line, so the
    new file is then pending and recorded as an agent's new note. `adopt()`, `record()`
    and every user's edit and undo convert first themselves and read the folder again,
    five times at most while an agent keeps writing such lines meanwhile (then
    `IndexBusyError`, recording nothing), so they work only from a read that holds none
    but the line an edit saves or removes, which that edit clears or hands to its new
    file. The last-seen copy is always stored without such lines, so one an agent writes
    during a call stays pending until the next conversion takes it. Answers the note
    files written.
  - The user's edits: `create_note`, `update_note(note_id, version, draft)`,
    `remove_note(note_id, version)`. Each records first, with no chat, any agent's
    change to the notes it touches that was not recorded yet, then moves the last-seen
    copy past its own write, even a write that failed partway, so it never shows as an
    agent's change. A new note's file name is never one the folder already has in any
    case, nor `memory.md` or `readme.md`. A new title renames the note's file, rewrites
    every `[[old-name]]` link to it, and moves its records to the new name. Removal is
    permanent and clears the note's text, title and file name from every record of it
    (for a note written straight into the index, every record whose index lines hold
    that exact line, kept with it once the user saves it as a file); only the removals
    list still names it. A save or removal refused for its draft or version writes
    nothing. The id a note written straight into the index was listed under still finds
    the note it became (`get_note`, `update_note`, `remove_note`); a save or removal with
    its old version answers as any stale one does.
  - `undo(change_id, is_forced)`: refuses a change that added a note or whose text was
    removed (`UndoNotOfferedError`), and one whose note changed since unless forced
    (`ChangedSinceError`).
  - `list_changes()`, `get_change(change_id)`, `list_notes()`, `get_note(note_id)`, `removed_since(moment)`.
  - `is_read_only=True` (a preview): reads work and create nothing, the lock file
    included; every change raises `MemoryReadOnlyError`.
- `agent_memory.paths.paths_from_environment()`: the paths under
  `AGENT_MEMORY_REPO_ROOT`, else under the current directory (the repo root supervisord
  runs apps from).
- `agent_memory.note_routes`: `register_note_routes(app, folder, refusal, on_changed)`
  serves `GET`, `PUT` (`{version, draft}`) and `DELETE` (`{version}`)
  `/api/memory/notes/<note_id>`; merge `NOTE_ROUTE_TABLE` into the app's route table. A
  save or removal from an old version answers 409 with the note as it is now; a note
  already gone answers 404; an index an agent kept writing meanwhile answers 503
  (`IndexBusyError`, after five tries); anyone but the owner gets 403 on every route; a `refusal`
  sentence answers every change with 403.

Agents write the folder without the lock, so a rewrite of `MEMORY.md` reads it again
just before replacing it, and starts again if an agent wrote to it meanwhile.
