# memory (the app)

The Memory app: one window over every memory the workspace's agents save in
`data/memories/` (one markdown note per memory, and `MEMORY.md`, the index each
agent loads). It reads and writes them only through the `agent_memory` library
(`system/libs/agent_memory/`), which the chat app's memory cards use too, so a
change made here is never shown as an agent's.

- **`/`**, the list: every memory with its title, summary, type and when it
  last changed, with search, a type filter and "Add memory".
- **`/notes/<note id>`**, a memory: its title, type, summary and text, the
  saved file as it is, which chat saved it when that is known, and Remove.
  The chat's memory cards link here.
- **`/changes`**, the recent changes: every change an agent made, newest
  first, those no chat could be tied to included, with Undo or Restore.

One document serves every page; the page reads its path. The API is typed
through the app SDK (`imbue.app_sdk`) and published at `/api/schema`:

| Route | Answers |
| --- | --- |
| `GET /api/memory` | Every memory as a row (`note_id`, `title`, `summary`, `kind`, `updated_at`, the time its file last changed, and `saved_by_chat_id`, the chat whose agent added it, `null` when no chat is known to have added it or the user did), and `is_read_only`. |
| `POST /api/memory/notes` | Adds a memory from a draft; 201 with the note, 400 with the editor's sentence for a draft that cannot be saved. |
| `GET`, `PUT`, `DELETE /api/memory/notes/<note id>` | One memory: read, save (`{version, draft}`) and remove (`{version}`), the note routes the chat app serves too (`agent_memory.note_routes`). A save or removal from an old version answers 409 with the note as it is now; one already gone, 404. |
| `GET /api/memory/changes` | Every recorded change, newest first, each with its `chat_id` (`null` when no chat could be tied to it), `note_id` while its note is there, and `can_undo`. |
| `POST /api/memory/changes/<change id>/undo` | `{"is_forced": bool}`: puts the note back as it was before the change; answers the change. 409 with the reason when the note changed since (send `is_forced` to undo anyway), 400 for a change that cannot be undone (it added a note, or its note was removed), 404 for an unknown one. |

Every `/api/memory` route, reads included, answers anyone but the workspace's
owner 403: memories are about the owner. A change that finds the index being
rewritten by an agent the whole time answers 503, asking to try again. The
document carries the chat app's origin label (`memory-chat-label`), so the
page links a chat on the chat app's real origin.

The app keeps nothing of its own: the notes are `data/memories/`, and the
change history is the library's state under `data/.apps/memory/`, which the
chat app records. It runs no recorder; the chat app does.

Served on port 8020 by the `memory` program; `MEMORY_APP_PORT`,
`MEMORY_APP_HOST` and `MEMORY_APP_PREVIEW` (a read-only boot beside the live
app, which answers every change with 403 and creates nothing) are how a
preview boots. The frontend lives in `frontend/` and builds into
`src/memory_app/static/`; see `system/apps/README.md` for the shared frontend
library and the npm workspace every frontend belongs to.
