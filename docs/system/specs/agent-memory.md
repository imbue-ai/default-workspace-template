# Agent memory: cards in chat and the Memory app

Status: implemented except S9 and section 12 (telling open chats about removed memories), which the next pull request of this stack adds (designed 2026-12-16; bare index lines are turned into notes, decided 2026-12-17).
Audience: implementers of the `agent_memory` library (`system/libs/agent_memory`), the chat app's memory recorder, routes and cards (`system/apps/chat`), and the Memory app (`system/apps/memory`).

Agents save memories as Markdown notes in `data/memories/`, with one line per note in `MEMORY.md`, the index each agent loads.
Before this, nothing showed the user that an agent had saved something, and the user had no way to manage the notes.
This adds:

- **A card in the chat** wherever an agent saved, changed or deleted a memory, from which the user edits or removes it.
- **The Memory app**, a built-in app to browse, search, add, edit and remove every memory, and to see and undo the agents' recent changes.

The library's README, the Memory app's README and the chat app's README ("Memory changes") document the routes and the files; this spec says what the user gets and why it works the way it does.

## 1. Success criteria

- S1. When an agent in a chat saves a memory, a card appears in that chat at the point where it was saved, without a reload, and is still there after a reload and after the chat app restarts.
- S2. From the card, the user can edit the memory's summary and text, and can remove the memory. The note file and its `MEMORY.md` line both follow.
- S3. This works the same for every agent whose transcript the chat shows (Claude, Codex, Pi, Antigravity, Grok), with no agent-specific hooks.
- S4. A change the app cannot tie to one chat is never shown in a chat. It is listed in the Memory app.
- S5. A change the user makes (from a card or in the Memory app) never appears as an agent's change.
- S6. The Memory app lists every memory, and lets the user search, filter by type, add, edit and remove, and see recent changes.
- S7. A user's edit never overwrites a change made since they opened the note; they are told, and keep what they typed.
- S8. Both surfaces pass the template's strict design-system checks and use the shared components.
- S9. A chat that was already open is told about memories the user removed since its last message, so it does not save them again.

## 2. Decisions

1. Changes are found from the folder itself, never from agent hooks or from reading tool calls.
   Main wires no after-tool hook for any agent, Antigravity declares hooks but never runs them, and agents write memories through several tools (shell appends and patches included), so neither a hook nor a tool call says reliably what a write did.
2. One library, `agent_memory`, owns the notes, the change history and a copy of the folder as last seen, under one file lock shared across processes.
   The chat app and the Memory app run as separate processes and go through it only, so the user's edits and the agents' changes are told apart in one place.
3. A memory written as a bare line in `MEMORY.md` (a list item that points at no file) is turned into a note when the app sees it.
   Every memory then has a file from its first save, which is what lets Remove clear exactly that memory's history; following a bare line through rewordings by similarity could not make removal reliable.
4. Which chat a change belongs to comes from the transcripts: every parser stamps each tool call with the memory file names it names, never its input.
5. Removing a memory is permanent, and Undo stays for changes an agent made.
   Someone who removes a sensitive fact expects it to be gone.
6. Memories are about the workspace's owner and feed every chat, so a visitor in a shared workspace sees that a memory was saved and nothing more.

## 3. The folder and the library's state

`data/memories/` holds one Markdown file per note, with YAML frontmatter (`name`, `description`, `metadata.type`), and `MEMORY.md`, with one `- [Title](file.md) — summary` line per note.
`README.md` there is not a note, nor is an index line that points at it.
An index line may put `—`, `–`, `-` or `:` before its summary; the library writes `—`.
A note keeps a type the library does not know, and a note with no `description` takes its summary from its index line.

The library's state is under `data/.apps/memory/`, written only through it:

| File | What it holds |
| --- | --- |
| `last_seen.json` | The folder as last seen, which an agent's change is worked out against. |
| `changes/<id>.json` | One change record per note per chat turn; the newest 1000 are kept. |
| `removals.json` | The memories the user removed, for 90 days. |
| `conversions.json` | Each bare index line that was given a file, and the note it became, for 90 days, while the note is there. |
| `lock` | The file lock every call holds, reads included. |

## 4. Finding changes

The chat app's recorder (`memory_recorder.py`) watches `data/memories/`, on each change to it and at least once a second.
Each look first turns every bare index line into a note (section 5), then compares the folder with the last-seen copy, splits the difference per note (each note's index line goes with it, and the index's other lines are a part of their own), and records each part once its chat is decided (section 6).
Writes to one note in one chat turn fold into one record, so they share one card.

- The first start with no state takes the folder as it is and records nothing; a card is never made for a change from before this shipped.
- A start with state records what changed while the app was down, with no chat.
- A look that fails for any reason is logged, and recording carries on at the next one.
- A secondary chat (a preview beside the live one) records nothing.

## 5. Bare index lines

A list item in `MEMORY.md` that points at no file is a note written straight into the index; headings, paragraphs and the README line are left alone.
The recorder's look turns each one into a note file and replaces the line, in place and indented as it was, with a pointer line whose summary is the line's own words, so the agent still reads the fact in the index:

- the title is the line's words, cut at a word boundary to at most 60 characters;
- the file name comes from the title, as for any new note;
- the description and the body are the line's words, and it has no type.

The new file is then found and recorded as the agent's new note, with its file, in the chat whose turn named the index (section 6).
Every bare line is converted, including those there before this shipped, on the recorder's first start before it takes the folder.
The id a bare line was listed under still finds the note it became, so a card or an app page opened on it keeps working.

## 6. Choosing the chat

A chat is mid-turn while its agent, or a worker below it, has a turn in flight, and it counts as mid-turn for 10 seconds after its turn ends; a room never is.
A change goes:

1. to the one chat mid-turn whose current turn's tool calls name the changed file;
2. else, for a note the recorder just made from a bare line, to the one chat whose turn names `MEMORY.md` (any other note no chat names may be another writer's, such as a worker's, so it never falls back to the index);
3. else, while the change waits for a transcript to name it (up to 10 seconds), to the only chat mid-turn;
4. else to no chat, even if only one chat is still mid-turn by then.

Two chats naming the file (or, for a note made from a bare line that no chat names, two naming `MEMORY.md`) give no chat at once.
A change with no chat is in no chat; the Memory app lists it.

Known limit: if the user edits a note by hand outside Studio's Memory app while exactly one chat is mid-turn, that chat gets the card.

## 7. Placing the card

The change keeps the id of the newest agent message in the chat's current turn when it was found, and the page draws the card right after the part of the conversation holding that message.
Most turns are drawn as a list of steps, so a card goes directly under its step and stays visible while the step is folded.
A card whose message the page does not draw goes after the nearest drawn message of the same turn.
Several writes to one note in one turn share one card, which stays where it first appeared.
Each record, and each change to the folder, is pushed to open pages (`memory_changes_updated`), which read the chat's changes again, so a card appears without a reload.

## 8. The card

One line in the style of the chat's other notices, with actions under it.

| What happened | Line | Actions |
| --- | --- | --- |
| The agent saved a new memory | Saved to memory: *title* | Edit, Remove |
| The agent changed a memory | Updated memory: *title* | Edit, Undo, Remove |
| The agent deleted a memory | Deleted memory: *title* | Restore |
| The agent changed other index lines | Updated the memory index | Undo |
| The change was undone | Memory change undone | none |
| The note is gone since | Removed from memory: *title* | none |
| The user removed the memory | Removed from memory | none |

- "Show changes" opens what was saved, or the changed lines, colored by what changed; "Open in Memory" opens the note in the Memory app while the note is there.
- Edit covers the summary and the text; the title and the type are edited in the app.
  Cancel over typed text asks before throwing it away.
- A save from an old version is refused, and the card says the memory changed while the user was editing, keeps what they typed, and offers to load the new version (S7).
- Undo or Restore of a change whose note changed since asks first, offering to undo anyway or keep the note as it is.
- Remove asks for confirmation (section 9).

## 9. Removing is permanent

Remove asks for confirmation ("Remove *title* from memory? This cannot be undone."), saying that backups and earlier conversations may still contain it.
It then deletes the note and its index line, and clears the note's text, title and file name from every record of it; those records cannot be undone, and their cards read "Removed from memory" with no title.
Only the removals list still names it, by its title and file name, for 90 days, so open chats can be told (section 12).
A memory that was a bare index line is removed the same way, together with every record that held that line.

## 10. The user's edits

Every edit the user makes, from a card or in the Memory app, goes through the library, which first records, with no chat, any agent's change to the notes it touches that was not recorded yet, then moves the last-seen copy past its own write, even a write that failed partway.
So the user's edit never shows as an agent's change (S5).
A new title renames the note's file, rewrites every `[[old-name]]` link to it, and keeps its records.
A new note's file name is never one the folder already has in any case, nor `memory.md` or `readme.md`.

## 11. The Memory app

A built-in app at `system/apps/memory`, on port 8020, shaped like Routines: a Python server over the library and a page built from the shared components.

- `/`, the list: every memory with its title, summary, type badge and when it last changed, with search, a type filter and "Add memory".
- `/notes/<note id>`, a memory: its title, type, summary and text, the saved file rendered as it is, which chat saved it when that is known, and Remove.
  A note names the chat whose agent added it, unless the note was ever deleted after it was added (an undo may put back a note other than the one that chat added).
- `/changes`, the recent changes: every change an agent made, newest first, those with no chat included, with Undo or Restore.

The app keeps nothing of its own and runs no recorder; the chat app records.
Its preview boots read-only beside the live app, answers every change with 403 and creates nothing.

## 12. Telling open chats about removed memories

An open chat still has a removed memory in its conversation, and has been seen to go on acting on it and to save it again.
So the next message a person sends a chat carries a hidden `<removed-memories>` block naming the memories the user removed since that chat's agent last heard of removals: at most 20 titles, newest first, then "and N more".
It asks the agent to treat them as forgotten: not to act on them even where they come up earlier in the conversation, unless the user says them again; not to save them again unless asked; and not to mention the note, which would read as the agent both knowing the memory and saying it is gone.
The page shows the person's words alone, as it already does for the context added to a build-app request.

- Only a send that carries the identity header gets the block; a script's, a routine's or another agent's send, the app's own notices, a slash command, a room's message and a secondary chat's send carry none.
- A chat's agent counts as told from its creation (it reads the index as it starts), and the stamp moves only forward.

Known limit: if the user stops the agent before it reads the message that carries the block, that chat is not told again.

## 13. Shared workspaces

A visitor in a shared chat sees each card's line with the memory's title, but not its text, and cannot open, edit, undo or remove it: the chat's listing answers them with no texts and no note ids, and every other memory route refuses them with 403.
The Memory app shows a visitor nothing: every one of its data routes, reads included, answers anyone but the owner with 403.

## 14. Origins

The library, the snapshot, comparison and undo logic, the line comparison in the card, and the Memory app's manifest, registration and icons come from PR 1182; its Claude hooks, transcript parsing and hand-written page were dropped.
Telling open chats about removed memories follows the behavior of PRs 798-801.
These were fixed on the way: the index's README line read as a missing file; an unknown type was changed to "user" on save; an index line using a colon was treated as a separate note; a note without frontmatter could not be saved until a summary was typed.

## 15. Limits

- On main, only Claude is told to save memories, so other agents' cards are rare until PR 1649 merges.
- OpenCode has no transcript in the chat yet, so its changes appear only in the Memory app.
- Changes made while the chat app is down are recorded at the next start with no chat.
- Pausing or switching off memory is out of scope.
