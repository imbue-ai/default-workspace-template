# files

Files: the workspace's file browser, the `files` app of the desktop's launcher,
supervised as the `files` program declared in
`system/supervisord.conf.d/files.conf`, which runs the `files-app` entry point of
this package (`src/files_app`). It serves the Files server on the app's port 8300
and registers `app.toml`.

The server serves the container's filesystem root, so a window opened at the
workspace can walk up to anything the workspace user can read; it is bound to
loopback with all operations enabled (browse, preview, upload, rename, delete):
the workspace origin is what gates access, exactly as for every other registered
app.

## The Files server

`server.py` answers a path the same way wherever its files are. `/<path>` is the
workspace's own file or folder (`local_files.py`), and `/__remote/<device id>/<path>`
one shared from the user's computer and read live from it (`device_files.py`);
both offer the verbs `sources.py` names. For either:

- a folder, or a file's `?view` / `?edit` page, is the frontend's `index.html`
  with the path's page data filled in (base64 JSON in `#index-data`: a folder's
  entries, or whether the file is small and reads as text and its size in bytes,
  which its page shows without asking again), and `?json` is that data alone;
- a file's plain GET is its bytes (a `Range` honoured), `?download` the same
  bytes saved under the file's name, and `?zip` a folder as a zip, written as
  it is sent (linked folders are not followed, and what can't be read is left
  out);
- PUT writes a file (creating the folders above it, writing through a symlink to
  its file, and keeping a written-over file's mode), swapped in whole so an upload
  cut short leaves the old file; MKCOL makes a folder; MOVE renames, never over
  something already there; DELETE removes;
- a path that isn't there is answered with `404.html` when a page was asked for
  (the request accepts `text/html` and is not a `?json`, `?zip`, or `?download`),
  and refused as below otherwise.

A computer's file server has no MOVE, and a folder there is not offered as a zip,
so those are refused, as is a MOVE from the workspace onto a computer. Each name
header a computer sends is made ASCII-safe: a name with a character outside
Latin-1 (the narrow space macOS puts in screenshot names) makes the forwarder
between the workspace and the browser answer with an error in place of the file.

A refusal is an `ErrorResponse` (`app_schema`): a `user_facing_message` naming
only the cause ("It's no longer there.", "Something with that name is already
there."), since the page's own words name the file; `detail`; and, for the cases
the page tells apart, a `kind` (`os_refusals.FailureKind`, which the frontend's
`FILES_FAILURE_KINDS` lists too, and a test holds the two lists together). A
sentence said in more than one place is defined once, in `os_refusals.py`,
and raised from there. A disk
error people can act on is classified by its errno: no permission
(`permission_denied`) or a read-only file system (`read_only`), out of disk
space (`out_of_space`, 507), gone (`not_found`), already there, a name too
long, a file where a folder should be or a folder already there, in use
(`in_use`), too large, or a link loop. A MOVE refused for want of write access says which end
refused (`destination_not_writable`, `source_not_writable`) without saying
read-only, since either end may lack permission or be on a read-only file
system. Any other disk error carries a `detail` only, so the page can say no
more than to try again. A computer's file server refusing a
change is "Your computer only shares this to read." (`shared_read_only`), "It's
no longer there." (`not_found`, which a read or a listing of a path the computer
says is gone answers too), or else "Your computer couldn't do this.", its status
and own text behind "See details". A refusal that is ordinary operation its
sentence fully explains says `routine: true`, so the page offers no agent for
it: in use, a name too long, and a computer that isn't answering. A refusal to a
`?download` or a `?zip` stays plain text, which is all the hidden frame a
download loads in can read, unless the request accepts JSON (the page asking
again why). A refusal to a page the browser loads (a window opening on a folder
it cannot list, or a file it cannot read) is `refused.html`, which the server
fills in, like `404.html` copied into the build as-is: the in-page failure
state, drawn with the page kit and the app contract's `mountFailureState`
(`fillsWindow`, so it is centred in the window it is the whole of), that
says what could not be opened and why, with what was tried and the status
behind "See details", Try again, and the remedies unless it is routine. Both
pages load the kit and the contract from `/_static/`, which the app SDK fetches
from the shell. Its route takes every GET of a file directly under `/_static/`,
answering 404 for any name but the shell's, so Files cannot open a file kept
there.

`/__files/assets/` is the frontend's build, and `/__files/api/connections` lists
what the user has shared with the workspace from their computers, read through
the latchkey gateway (`gateway.py`), whose address and credentials every
supervised program inherits. A share is a file-sharing permission the workspace
holds (`minds-file-server-read-<device id>:<path>`, and `-write-` beside it when
changes are allowed; a computer whose Imbue Studio predates per-device grants
names no device id); `connections.py` reads them per device, notes whether Imbue
Studio keeps a synced copy at `~/synced_folders/<device id>/<path>` (two-way with
write access, one-way with read), and asks Imbue Studio on each computer how its
syncs stand (`/minds-api-proxy/api/v1/agents/<MNGR_AGENT_ID>/folder-syncs`, which
the workspace's per-agent baseline permission covers). Each share carries the
part of Studio's record of its sync that Files shows (state, failure message,
progress), checked as it arrives; a copy whose computer did not answer, or
answered in a shape Files does not read, is listed with no record, which reads
as "can't check". Because the server asks, not the viewer's browser, this works
the same in Imbue Studio, a plain browser, a phone, or a share link.

A page reads `/__files/api/connections` every 3 seconds while a sync is
carrying something across and every 15 otherwise, only while the window is on
screen, and again at once when it comes to the front or the shell shows it.
Each time it also lists again the folders on screen (the open one, and each
column's), so a file added to a live share on the computer shows without
leaving the folder. Workspace folders on screen, a synced copy among them, are
also checked every 2 seconds through `GET /__files/api/stamps?path=...`, one
stat a folder answering a stamp that moves when anything in it is added,
removed or renamed; a folder is listed again only when its stamp moved, so a
file a sync brings in shows within a couple of seconds.
The server's `connections_cache.py` answers every ask for 2 seconds after a
read, so however many windows ask, the computers are asked at most that often,
and with no window on screen they are not asked at all. A read asks each
computer for its grants (`permissions/self`) and its syncs, both answered from
memory on the computer, and probes only the shares it has not seen before
(and, on a computer answering again after it did not, those that did not
answer), so a quiet listing costs two short requests per computer. A computer
that does not answer (asleep, Studio closed) has the shares it last granted
listed as unreachable, and its copies' syncs as unknown, rather than failing
the listing. A computer that grants per device serves its
files under its id (`/minds-api-proxy/api/v1/files/<device id><path>`, which is
what its grants match); one that predates that serves them with no id
(`/minds-api-proxy/api/v1/files<path>`). Either way the device also goes in the
`X-Latchkey-Device` header, which routes the request to it.

`/__files/api/schema` is the OpenAPI document of the app's routes, built from its
url map (the app SDK, `imbue.app_sdk`); the manifest's `api_schema_path`, which the
visiting-agent primer links. The server's route table says what each route
exchanges: the connections listing answers the `Connections` model and refuses
with `{"detail": ...}`; the file routes serve files of any kind, so they are
declared schemaless with what they answer (`?json` page data included).

## The frontend

`frontend/` is a Mithril app on the shared `system/libs/workspace_ui` library,
one package of the npm workspace at `system/package.json`. Its vite build writes
`static/` (gitignored), which the server serves under `/__files/assets/`: the
files there are named by their content, so a browser keeps them, while
`index.html`, which names this build's, is read afresh for every page. The PDF
view and the markdown view are each a chunk of their own, and the viewer each
one's frame runs (and PDF.js's worker) is built as a self-contained classic
script beside it; PDF.js's runtime files keep their names under `pdfjs/` and are
revalidated. Everything
after the page goes over the server's HTTP API, which
`frontend/src/models/server.ts` wraps.

A folder window has a sidebar, a toolbar (the path, the view switcher, the +
button, and the view options), and the folder. The sidebar lists Shortcuts
(Workspace and Uploads, each shown when it exists) and Connected: every file
and folder shared from the user's computers, each drawn with the folder views'
own folder or page icon and a small badge over its corner for how it reaches
the workspace (a chain: linked, read live from
the computer; circular arrows: synced, a copy kept here, turning while the
copy is being made or a change carried across), and its own entry
wears the same badge wherever a folder view lists it. After the label come
marks only when there is something to say: a "Read-only" word badge, a filled
orange disc when Imbue Studio says a sync stopped. A sync Studio has switched
on but isn't running (mostly for a moment, as Studio starts) gets no mark, and
its tooltip says it isn't syncing right now. (A sync switched off in Studio is
not listed as one: its folder shows as a live share.) A share whose computer is
not answering is greyed out, icon and all. Inside a copy, a stopped sync says so above the
entries (with Studio's reason), and an empty copy that is syncing says how far
along it is. The row's tooltip says, without repeating
the name, how it reaches the workspace and how it stands. A synced share opens
at its copy, the others live. Where Imbue Studio frames the workspace (it says
`opensLocalFiles` with `minds:embedder-capabilities`, which the shell passes on
in each window's handshake), the list ends in "Manage connected files": it
sends `minds:open-local-files`, and Studio opens its Permissions pane at Local
files, where the user shares files and folders, stops sharing them, or turns
syncing on; coming back to the window reads the list again. A plain browser, a
phone or a share visit never shows it; with nothing shared, the section there
says to share from Imbue Studio. Something dragged in from the computer onto a share's row
uploads into that share, as onto any folder. The sidebar's width is dragged from
its edge (double-click puts it back) and kept with the other preferences. Jumping to a sidebar row starts the
column view afresh there; drilling down into a folder that happens to be a
shortcut keeps the columns already open. There are no back and forward
buttons (Cmd/Ctrl+[ and ] still move through the history), and no search.

The folder is laid out as icons (image files as thumbnails), a list with
sortable columns, or columns that open to the right as folders are chosen and
end in a preview of the file chosen. The layout, the sort order, and whether
"system files" (dotted names) show are kept in the browser's localStorage and
shared by every window.

- Click selects, Cmd/Ctrl-click toggles, Shift-click extends; a double-click (or
  Enter) opens. F2 renames in place, Delete deletes after a confirmation,
  Cmd/Ctrl+A selects everything, Cmd/Alt+Up goes up a folder, Cmd+[ and Cmd+]
  go back and forward, and typing a name jumps to it.
- Right-click on an entry offers Open, Open in New Window (a folder), Edit (a
  text file), Download (a folder as a zip), Rename, Copy Path, and Delete,
  ahead of the workspace's own element-menu rows; right-click on a folder's
  background offers New Folder, New File, Upload Files, and Upload Folder,
  which the + button offers too.
- Download, here and on a file's page, loads the file's `?download` (a folder's
  `?zip`) in a hidden frame (`workspace_ui`'s `startDownload`), so the request
  carries the workspace's session inside Imbue Studio. The frame reads only the
  words of a refusal, so the page asks the server again for it in full (the
  same URL, accepting JSON, its answer left unread if the file comes this
  time) and tells it as any failed action: a toast that stays with its
  remedies where it owes help, a note that goes where it does not, and for an
  item that is gone that it isn't there anymore, its folder read again.
- Files dragged in from outside upload into the folder under the pointer (a
  folder's tile or row, a column, a shortcut, a path segment) or else the folder
  on show, folders included; entries dragged onto a folder move into it, except
  to or from a folder read live from a computer, which says it can't. An
  upload whose name is taken asks whether to replace it or keep both. Uploads
  show their progress in a panel at the bottom right, which goes away a moment
  after the last one lands and stays up when one failed.

A failed request is told through `workspace_ui`'s reader (`models/failures.ts`):
a sentence naming what failed, then the cause the server gave (`Couldn't move
"notes.txt" into "reports". You can't add things to that folder.`), with what
was tried in full (`Tried to move /home/user/notes.txt into
/home/user/reports/`), the status and the server's text behind "See details".
The cause is the server's sentence, except where its words depend on what the
person was doing: no permission and the side of a move that refused are worded
by kind and then operation (making something in the folder on show, changing
an item in place, moving it), so a rename, which the server sees as a move,
speaks of the folder the item is in. A request nothing answered says only that.
A sentence says to try again only where the person does so by doing it again
(an action, told in a toast), never beside a Try again of its own (a folder or
file that could not be loaded): an unexplained failure ends "Try again." in a
toast, and an item in use adds "Try again in a moment." to the server's cause
there and nowhere else.

A failure that owes the person help leaves a toast that stays, on which the
page's `Toasts` draws "Ask an agent to fix this" where a shell frames the page,
and "Report a bug" only where no agent can be asked. That is every failure
nothing explained and every refusal that leaves the person unable to do what
they meant, known cause or not: a folder that can't be written, a move onto a
name already taken, no permission, a computer that shares read-only. The ask (`askAgentFromToasts`, sending the
toast's `agentRequest` through the app contract's `askAgentToFix`) carries the
sentence and the details, which say what was being done and where, to the chat
about Files, opened beside the window (the
main chat where there is none to take it). For a refusal the server explained,
the operation is the agent's task: to do what the person was trying to do if it
can, and otherwise to say why it can't be done and what they can do instead. A
failure nothing explained, alone or among the items of one change, is left as
a fault for the agent to find and fix. The shell writes the message's `/assist`
lead and toasts a refused ask itself. No agent is offered where trying
again is the whole remedy: a request nothing answered, and a refusal the server
calls `routine` (in use, a name too long, a computer that isn't answering).
Those leave a note that goes, its details behind "See details" (opening them
keeps it up).

A full disk leaves a toast that stays with "Ask an agent to free up space" in
place of the toasts' own ask. It goes to the main chat (the `main-chat`
delivery: that chat is already running, and one made for the ask would need
disk) with freeing up space as its task. The button reads "Asking an agent…"
until the shell answers, and the toast goes once the ask is delivered; the
shell toasts an ask it could not send.

An item the server says is gone (`not_found`, never the sentence) is not told
as a refusal. Deleting it is not a failure at all: no note, and the folder is
read again, so it goes from the listing. A move, a rename, a save or a download
of it says `"todo.md" isn't there anymore. It may have been moved or deleted.`
in a note that goes, and the folder it was in is read again.

A name already taken is the name field's to say, with no remedies: the rename
field in the folder (checked against the listing, then the server, and the
folder read again), the Rename dialog of a file's page, and the name dialog of
New Folder and New File in a computer's live share, which stays open on it. A
rename the server refuses is a failed action like any other: the field closes,
a toast says why, and the folder is read again. What could not be loaded is said in its
place with `workspace_ui`'s `FailureState`, its lead action Try again and, for
a failure that owes help, "Ask an agent to fix this" ("Report a bug" where no
agent can be asked): a folder that cannot be listed and a file whose text
cannot be loaded (formatted markdown included) fill the page with it, and a
column of the column view and the sidebar's list of what your computers share
show it inline. A file that is gone is told so with no Try again, which could
only find it gone again. The uploads panel is where a failed upload is told, not a
toast: its row says why in short (interrupted, no permission, a read-only
folder, shared to read only, out of disk space, or failed), with the whole
sentence, what was uploaded into which folder, and the server's text behind its
"See details". Once nothing is moving, a panel with any failed upload that owes
help offers one "Ask an agent to fix this" for all of them (its one failure
button, so primary), telling the agent
each file, its folder and why it failed ("Ask an agent to free up space", to the
main chat, when the disk is full); and a file
whose location is too long for a window of its own is told rather than asked of
the shell.

Under 520px of the frame's own width the window lays itself out for a phone:
the sidebar floats over the folder from a button at the toolbar's start, one
tap opens, and every entry carries a "..." button with its menu. The column
view needs more room beside the sidebar, and is offered only from 700px.

## Opening a folder or a file

The manifest's one launch path is `/home/user/workspace/` with an optional `path`
param (an absolute path, since Files serves the filesystem root), so a plain launch
opens the workspace folder and the shell opens a Files window at
`/home/user/workspace/?path=<folder>` when asked for one (`workspace-layout open
files --path /home/user/workspace/data/notes/` is the same thing). The page shows that
folder in place and reports it as its location (`shell:location`,
desktop-interface contracts.md section 7), as it does after every move, so the
window's stored path follows, a reload reopens the folder, and the window is
titled after it. A `path` that names a file opens that file's page instead.

Framed by the shell, opening a file opens its `?view` page in a Files window of
its own, and Edit its `?edit` page, each through the app contract's `shell:open`
with `ifPresent: "focus"`, so a window already on that page is raised instead of
a second one opening. Outside the workspace the page opens in place. A file's
window is for that file alone and is closed when done with: it offers no way
back to the folder, and deleting the file leaves it saying so. A view page draws images, video, and audio in the browser's own
viewers, a PDF with PDF.js and markdown formatted (both below), and text as text; an image zooms around the pointer with a pinch (on a
trackpad, or two fingers on a touch screen) or Ctrl+scroll, and moves by
dragging while zoomed, never past its own edges (`views/ZoomableImage.ts`, with
`@panzoom/panzoom`'s own gestures). An edit page is a text editor
that saves with Save or Cmd/Ctrl+S. Both offer Download, Rename, Copy Path, and
Delete, and a view page of text an Edit icon beside Download.

`frontend/public/404.html` is Files' own "not found" page, copied into the
build as-is and served, with status 404, for every page asked for that does not
exist. Nothing is filled in there, so the page reads the path asked for from its
own address, names it, links the nearest folder above it that exists (asking each
folder's `?json`), and posts the location beacon, titled after the missing name.

A PDF's view page draws it with PDF.js (`frontend/src/pdf/`, whose code loads only
when such a page opens): every page scrolled through, each drawn as it comes into
view, with its text selectable and its links live, under a bar with the page in
view (a field to jump to another), the page count, and the zoom (out, fit to width,
in); a pinch or Ctrl+scroll zooms around the pointer, as on an image. A link within
the document moves within it, and a link out of it is followed as any link in the
page is (the app contract's link rule). PDF.js parses bytes nobody vouches for, and
the Files origin can change the whole workspace, so PDF.js runs in a viewer frame
(`frontend/src/viewerFrame/`): sandboxed with `allow-scripts` alone, which has no
origin, under a policy that reaches no network (`viewerFrame/frameDocument.ts`, with
what PDF.js adds in `pdf/framePolicy.ts`), and never runs a PDF's own JavaScript.
The frame's bootstrap is handed one end of a message channel the moment it says it
is listening, while the frame can hold nothing but the document the page gave it;
the viewer's code comes on that channel, and from then on the viewer and the page
talk on it alone (`viewerFrame/ViewerFrame.ts`). It dies with the frame's document,
so a document that took the viewer's place could neither ask the page for anything
nor be sent anything; and the bootstrap takes no drop, which would load in the
viewer's place. The
page alone talks to the server (`session.ts`): it reads the file in ranges
(`ranges.ts`: its length from the first answer's `Content-Range`, each later range
of that same version, by `If-Range`), so a large PDF's first page shows without
the whole file being fetched, and hands the frame, by message (`protocol.ts`), the
viewer's code, PDF.js's worker, and each of PDF.js's own files it asks for: its
character maps, standard fonts, and image decoders, which the build ships under
`static/pdfjs/` with their licences. A PDF that cannot be shown (damaged, protected
by a password, or not readable from the server) says so and offers Download. The
browser's own PDF viewer is not used: Chromium does not run it in a sandboxed
frame, and every Files page sits in two, Imbue Studio's and the shell's.

A markdown file's view page (`.md` or `.markdown`, once the server says it reads as
text) draws it formatted, as GitHub draws a README (`frontend/src/markdown/`, whose
code loads only when such a page opens): headings, emphasis, lists and task lists,
tables, quotes, code blocks (not highlighted), front matter shown as written above
the document, and the HTML a file carries once DOMPurify has taken out anything
that runs, restyles the viewer, or sends a form, and the address off every link
but an HTML one (an SVG link, or an image map's, would take the frame itself
elsewhere when clicked). It wears the page's theme: the
page reads the theme's values off its own root and hands them over, and again
whenever the page puts on another theme (`theme.ts`). A link within the document
moves within it (a heading's id is GitHub's, `user-content-<slug>`); a link to a
file or folder, by a path relative to the file, an absolute path, or a `file:` URL,
opens that file's view page, at the heading it names; any other link is followed
as any link in the page is (the app contract's link rule). A markdown file is text
nobody vouches for, and drawing it means turning it into HTML, so it is drawn in a
viewer frame as a PDF is: the page reads the text, as it does for any text file,
hands it over by message (`protocol.ts`), and resolves every link the frame hands
back itself (`references.ts`), one name of its path at a time: a name that decodes
to hold a slash, a dot name, or an empty one before the last would name another
place once written back into an address (`//host` is another host), so it leads
nowhere. The frame cannot read a picture either, so the page
reads each one the file shows that Files serves (by a path relative to the file, an
absolute path, or a `file:` URL; only a name that is a picture's, at most 20 MB of
one, four at a time and each within a minute, and none once a document's have
passed 256 MB: `pictures.ts`) and hands over its bytes, asked for once however many places show
it; a picture on the web is not fetched, and it, like one that is missing or too
large, shows its description and why it isn't shown in its place. The Edit icon opens the text in the editor, as for
any text file, and Done there shows it formatted again.

## Opening a linked file or folder

The manifest also registers the `open:file` message (`[[message_handlers]]`,
desktop-interface contracts.md section 5.6), which the shell sends when a link
to a file or folder is clicked in any app (a `file:` URL the app contract hands
it, such as a chat's link to an absolute path). The shell shows the path's
`?view` page in a Files window: a file's view page, or, for a folder, the folder
itself, since Files reads `?view` on a folder as the folder. A window already on
that file or folder, as `/a/b`, `/a/b/`, or `/a/b/?view`, is raised instead of
opening another. A window on a file's view page is also reloaded
(`reload_when_raised`), so a file rewritten under the same name shows its new
content; a folder's window is only raised, since it keeps itself current.

## Tests

`system/test_app_manifests.py` checks the manifest against the program line, and
`system/test_supervisord_layout.py` the program block. `src/files_app/server_test.py`
drives the Files server over a temporary folder and an in-memory gateway
(`testing.py`'s `FakeComputer` answers as a computer's file server does, and as
its Studio does), and `connections_cache_test.py` the cache over it. The
frontend's own vitest suites sit beside its sources (`npm test` at `system/`).
`test_files_app.py` (marked `browser`) runs the Files server over a temporary
folder (`conftest.py`, with the shares stubbed) and drives the app in Chromium:
the three views, selection, rename, delete, new folders, uploads by picker and
by drop, the sidebar's rows and resizing, the phone layout, and the file
pages. The shell's
`test_e2e.py` runs the Files server to check that files open in workspace
windows.

`test_files_pdf.py` (marked `browser`) opens PDFs written by the test: every page
drawn with its text and the page count, jumping and zooming, drawing inside a frame
with the shell's sandbox list, the PDF frame's lack of an origin and of the network,
links within and out of a document, the character maps reaching the frame through
the page, a damaged PDF and a password-protected one, and a large PDF whose first
page shows after under half of it is read.

`test_files_markdown.py` (marked `browser`) opens markdown files written by the
test: a document drawn formatted, Edit showing its text and Done showing it drawn
again, the markdown frame's lack of an origin and of the network, a file's own
script never running, links within a document, to another file's heading, and out
of the document to the shell, the frame wearing the page's theme as it changes, and
the workspace's pictures drawn while one from the web, and one missing, say why
they are not.
