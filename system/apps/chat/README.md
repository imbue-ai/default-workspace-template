# The chat app

The agent harness UI: live conversations with mngr-managed agents, one page per
chat, rendered inside a window's iframe at the chat's own registered origin. It
is an app of the workspace like the terminal or Files (the desktop
interface, `docs/system/blueprint/desktop-interface/`): the shell knows it only
through its manifest (`app.toml`), its registry row, and the browser-side
contract; everything about chats lives in this app's own pages and routes.

## What it serves

The `chat` program (declared in `system/supervisord.conf.d/chat.conf`) runs
`chat-app`, the console script of this package, from the workspace venv
(`.venv/bin/chat-app`; the mngr harness plugins are dependencies of this package,
so the venv carries them). At startup it registers
its manifest and port 8010 through `system/scripts/forward_port.py`, follows
the agent lifecycle event file the workspace's `agent-observer` program (`mngr
observe`, its own supervised service) writes, and serves:

- `GET /`: the chat root, the built `root.html`: the chat list down the left
  (`frontend/src/root/`, grouped by the chat that started each helper and
  ordered by recency under the main chat, each row ending in how long ago the chat was last
  active ("5m", "3d"), with rename, make main, restart, stop, and delete) beside an inner
  frame of the selected chat's page. The selection is the `chat` query parameter,
  so the root's path is `/?chat=<chat-id>`, which it reports to the shell with the
  chat's title. Loading the page sends and writes nothing. With nothing selected
  (opened bare, or after the chat on screen is deleted) it shows the main chat
  (below), else the most recent chat, and with no chats and an account signed in
  one awaiting its first send (`POST /api/chats/awaiting`, held in memory until
  that send launches it). With nothing signed in it starts no chat for an empty
  list: the empty list says "Connect an AI provider to start chatting." with a
  "Choose a provider" button, so a new workspace's welcome chat lands alone.
  A chat leaves the list the moment its delete is confirmed and comes back if
  the delete is refused, and with no chats left the one awaiting its first send
  is only asked for once no delete is on its way. A name another chat has keeps
  the rename field open with a line under it. Any other failed stop, restart,
  rename, delete or make-main says why in a lasting toast that names the chat
  (`frontend/src/chatToasts.ts`; the chat app's reason behind See details, or that
  the workspace didn't answer, so whether it happened isn't known), with Try
  again where it can help (a rename's opens the field again on the name typed)
  and "Ask an agent to fix this" for a failure that owes help. A chat page has
  its own toasts, for its failure page's buttons failing again and for a "Start
  a new chat" that was refused.
  With nothing signed in, a chat awaiting its first send shows "Connect an AI
  provider to start chatting." and a "Choose a provider" button above its
  composer, which stays in view (holding any draft) but disabled. The root opens
  the provider chooser over everything it frames as soon as the chat it shows is
  in that state, once per chat, and also once with no chat to show while nothing
  is signed in (a new workspace before its welcome chat is opened or its agents
  are first listed); the first chat it shows after that counts as opened for, so
  a chooser the user closed stays closed when the welcome chat arrives. The
  notice's button, and the empty list's, open the root's chooser again
  (`frontend/src/models/firstSendChooser.ts`; a chat page no root frames
  opens its own as the notice appears). This is the one place the chooser opens
  for a missing provider (the New chat button opens the awaiting chat, and an
  intake's first message goes into its composer, with no dialog). Being the
  root's, the chooser stays up, with any sign-in under way, when the selection
  moves (the seeded welcome chat arriving). The sign-in it produces launches the
  chat awaiting its first send on screen when it finishes, with no message, so
  its agent is up before the user has typed; one that finishes with no such chat
  on screen launches the first the root shows after it, and the root starts no
  chat for an empty list meanwhile. Once per page load, when a chooser of the
  root's is drawn with its providers listed while the shell shows the root and
  its frame is laid out, the root posts `minds:provider-chooser-on-screen {}` to
  the Imbue Studio chrome (forwarded up by the shell), which lifts its cover over
  a new workspace on it. Whether
  anything is signed in is decided from a fresh read of the account list; the
  New chat button then names no account, so the chat app picks it as the create
  runs and an account signed out since the page read the list is never the one
  a new chat starts on. A create the chat app refuses for any other reason says
  why in a toast rather than opening a chat. Every page is told when the
  account list changes (`accounts_updated` on `/api/ws`, from a poll of the
  account index) and reads it again, so a chat whose account was removed
  elsewhere shows the signed-out notice at once; a send refused for it anyway
  offers "Choose a provider" in place of Try again. Each account carries when it
  last finished a sign-in (`signed_in_at`, kept in its own folder), so a turn
  that failed on the chat's sign-in before then reads "Signed in again." in
  every open chat (a turn of the chat's current agent only: an earlier agent's
  failure was on that agent's account). While the chat app is sending the refused message again
  itself (its agent's snapshot reports `is_resending_after_sign_in`), the turn
  says so; otherwise it offers to send the message again while it is still the
  chat's newest turn, and after a resend that stopped partway, the messages it
  did not get to. Once a refused message is sent again right after its
  sign-in error, before the user writes anything else, the original and the
  error are hidden, so the message shows once.
  The list's right edge drags to resize it (100px to 480px, 180px by default,
  kept per browser). On a phone-sized touchscreen (the shell's rule: a short side at
  most 500px and a long side at most 1000px, either way round), or a window at
  most 500px wide under a mouse, the root takes its phone layout
  (`frontend/src/compactLayout.ts`, docs/system/blueprint/desktop-interface/plan-phone-interface.md):
  a header with a list button, the chat's title and a kebab offering what a
  right-click on its row in the list offers, and the list in a drawer over the
  chat; with nothing selected the drawer is open over an empty chat. On a
  touchscreen the header is 44px and each drawer row a finger's height with a
  kebab of the right-click menu's verbs; under a mouse the header is 36px and
  the drawer holds the list as the wide layout draws it, at its dragged width.
  The root tells each chat page it frames which layout it is in, and
  a page in the phone layout opens its model menu from a settings button at the
  composer's left, with submenus sliding over the card, effort as segments, and
  the Source view switch as a row. An
  `intake` query parameter names a pending intake (below) the root applies once
  (`docs/system/blueprint/post-launch-paths/`): the text goes into a composer,
  unsent, a chat is picked from a picker the root opens over the list, or a chat
  awaiting its first message is launched through the provider chooser; the root
  then reports the selection alone, so a reload applies nothing again. The root
  drives its inner frames through the page's same-origin embed API
  (`frontend/src/embedApi.ts`), and through `frontend/src/root/relay.ts`, the
  one module the embed ratchet allows, hands them the shell's handshake and
  forwards their `minds:`, `shell:focused`, `shell:open`, `shell:draft-text`,
  `shell:message`, and `shell:open-link` messages, and their `shell:avatar-flight` with its
  box put in the root's own viewport, and passes the desktop app's answers to them
  (`minds:provider-sign-in-ack`, `minds:permission-resolutions`) and the shell's
  `shell:avatar-flight-taken` back down. Their `shell:agent-working` and `shell:avatar-hold` it
  keeps, and sends the shell one of each of its own for all of them (see "Telling the shell a
  reply is under way").
- `GET /<chat-id>` (and `/<chat-id>.<agent-id>.<session-id>` for a subagent view): the
  chat document, the built `chat.html` with the chat's ids, its kind
  (`system-interface-chat-kind`), whether it is the welcome chat, the one a
  first-run workspace opened on, with nothing yet answered to its welcome
  (`system-interface-chat-welcome`), the workspace hostname, and the origin
  label of the terminal's pty (the terminal app's while no pty is registered) in
  meta tags. The kind is what a page goes by until the chat list reaches it, the
  welcome tag is the page's only word on its chat being the welcome chat with
  its welcome to come, and a subagent view's document says of its chat what the
  chat's own does. Every chat page reports its path and the chat's title to the
  shell.
- Every `/api/chats/<chat-id>/...` route (events, streams, sends, model choice,
  the queue actions, presence and watchers, a notification's desktop bubble, the next-step suggestions,
  destroy, rename, make-main, start, stop; the subagent reads under
  `/api/chats/<chat-id>/agents/<agent-id>/subagents/<session-id>/`),
  `/api/chats/create`, `/api/chats/awaiting` (the chat an empty chat list opens on),
  `/api/chats/first-chat-handover` (what a program inside the workspace leaves for the workspace's
  first chat; see "The first chat's handover"), `/api/chats`,
  `/api/harnesses`, `/api/suggestions/new-chat` (the things to try in Studio on a chat nobody
  has spoken in), `/api/uploads` (and a chat's own uploads under
  `/api/chats/<chat-id>/uploads`),
  `/api/claude-auth`, `/api/accounts`, `/api/lanes`, `/api/latchkey`, and
  `/api/secret-requests` (an agent's `request_secret.py` files a secret request;
  the transcript's secret card submits, declines, and re-reads it). The per-chat
  `cloud-connections` routes are the permission card's offer of the account's own
  connections ("Cloud connections" below).
  `/api/agents` is the plain listing of every mngr agent (the loopback callers'
  view of background agents too); the older `/api/agents/<id>/...` spellings of
  the per-chat routes are gone. Beside each agent's chat and busy verdict it
  says what the agent is (`kind`: `chat`, `worker`, `room` or `primary`), its
  `title`, whether it carries a non-empty `archived_at` label (`is_archived`: a
  chat's agent a handoff retired, or a worker stopped on purpose), whether it is
  the main chat's (`is_main_chat`), and `last_engaged_at`,
  the epoch seconds of the latest engagement with its chat or of its process
  starting: the clock the chat's memory priority ages on, kept for workers too.
  The workspace memory command (`system/services/oom_priority/bin/workspace_memory.py`)
  and the Caretaker's check read their agents from `?tracked=true`.
- `POST /api/chats/<chat-id>/interrupt`: restarts the chat's agent, named by
  its id, with `mngr start --restart --no-resume` (each harness resumes its own session),
  refusing the services agent and a chat that is converging. It, the queue flush, Stop and a taken
  offer of cloud connections restart the chat's agent through one guard: refused while a switch is in
  flight on the chat, of the agent the chat has once the restart is under way, and until it ends a
  recurrence call on the chat is refused `converging`. Its optional body
  (`InterruptAgentRequest`) asks for more: `only_if_idle` leaves a chat that
  has not ended its turn running and answers 409 with what it is doing
  (`busy_with`); `keep_queue` resends what was queued for the agent as one turn
  after the restart; `upgrade_agent_files` (what `update-self`'s restarts and
  `message_chat.py --interrupt` send) runs the restart as `mngr upgrade
  <agent> --force`, which stops the agent, rewrites its mngr-written files with
  the workspace's mngr and starts it again under one hold of mngr's host lock,
  so no send or other start brings it up in between, and answers what it did
  with them (`agent_files`: `upgraded`, `current`, `unsupported` or `failed`,
  with `agent_files_detail` saying why for the last two). When that leaves the
  agent unrestarted (current, unsupported, or failed) the plain restart
  follows, so the chat always comes back.
- `/api/ws`: the chat pages' socket, carrying `chats_updated` (a `ChatSnapshot`
  per chat, the agent-level facts under `active_agent`, the epoch seconds of
  its last message from the UI as `last_messaged_at`, and the later of that and
  its agent's last finished turn as `last_active_at`, which the chat root's list
  orders on and shows; beside them the main chat's id, and
  `is_first_conversation_pending`, see "Telling the shell the first
  conversation is under way")
  the provisional-chat events (`provisional_chat_created`,
  `provisional_chat_completed`; a discard's carries the messages the chat held,
  dropped with it, and is replayed for 15 minutes to a page that connects later,
  so the page that sent them puts them back in the box; a failed create's
  carries its `failure_kind` when it is one the page words itself),
  `accounts_updated` whenever the account index changes, whichever process wrote
  it, `settings_updated` whenever a settings route writes the workspace's chat
  settings, and `suggestions_updated` (`{"chat_id"}`) whenever a chat's stored
  next-step suggestions are replaced or removed.
- `/api/recurring-chats/<key>`: the recurring chats (below). `POST
  .../recurrences` starts the key's next recurrence, `GET` names the key's chat
  and its current recurrence, and `DELETE` removes the key. Only the
  workspace's own programs reach them: a request from loopback, under a
  loopback `Host`, with no `X-Imbue-Identity` header; any other gets `403`.
- `POST /api/focus-chat`: what the shell posts for the Imbue Studio app's `minds:focus-chat` (the user opened a
  chat's notification), since the manifest registers the type under `[[message_handlers]]`. It takes the
  message's `chatId` and the `client_id` the shell adds, and asks the shell's `show` op
  (`focus_chat.py`) to put the chat root with the chat selected (`/?chat=<chat-id>`) on that client's
  screen, the chat's own page (`/<chat-id>`) counting as already showing it and a subagent view not,
  and a chat root window (`/`) on screen allowed to be moved to it. With no `chatId` (the Imbue Studio app
  entering a new workspace) it shows the chat root as it stands: a chat root window at `/` or on any chat
  the app lists or holds provisionally counts as already showing it, no window is moved, and with none the
  pinned window comes up at `/`. The shell picks the window. It
  answers the shell's `shown` and window id; `400` for a chat or client id of the wrong shape, `403` in a
  secondary chat, and `502` when the shell cannot be reached, refuses, or answers something else.
- `POST /api/show-new-chat-pointer`: what the shell posts for `onboarding:show-new-chat-pointer`, which
  another app's page sends to have the user pointed at the chat list's New chat button (the onboarding
  checklist's first entry). It takes the `client_id` the shell adds and asks the shell's `show` op
  (`new_chat_pointer.py`) to put the chat root on that client's screen at `/?open=new-chat-pointer`: a
  chat root window on screen is pointed at it and comes forward, else the pinned window comes up. The
  root draws its coach mark at the button and keeps the chat it shows. It answers as `/api/focus-chat`
  does, with the same refusals.
- `/api/health`: `{"status", "is_frontend_built", "agent_events"}`, the probe
  the update apply polls on the `--preflight` boot and on every critical app
  after the restart. `agent_events` (`{"is_stream_healthy", "detail"}`) says
  whether lifecycle events are actually reaching this instance; `status` stays
  `ok` either way.
- `GET /_static/app_contract.js` and `GET /_static/workspace_theme.css`: the shell's
  built app contract module and the page kit's stylesheet, for the pages this app
  writes whole: the page `/` and the chat pages answer when this app's frontend is
  not built, and the page an address the chat no longer serves gets. Each is the
  shared in-page failure state (`mountFailureState`); the not-built page offers
  "Report a bug" through the shell, shown only when the shell's handshake says
  Imbue Studio can open one. `404` when the shell's frontend is not built either.
- `GET /api/schema`: the OpenAPI document of these routes, built from the app's url map
  (the app SDK, `imbue.app_sdk`), with the request and response models of the routes that
  validate with pydantic published as schemas; the manifest's `api_schema_path`, which the
  visiting-agent primer links.
- Agent-authored files by their absolute on-disk path (`file_serving.py`), so a
  chat's markdown can show an image the agent wrote.

## The agent observer

The chat does not run an observer of its own. `agent-observer`
(`system/supervisord.conf.d/agent-observer.conf`) runs `mngr observe --quiet`
from the primary agent's work dir, and every chat instance follows the event
file it writes through mngr's `ObserveEventFollower`. supervisord starts the two in no
guaranteed order, so the chat starts without the observer: its instances API
answers `503` until the observer's first full snapshot is folded, and
`/api/health` reports the outage. When the observer dies mid-run the chat keeps
serving its last known list and reports degraded; the returning observer's
opening snapshot replaces the folded view and the health recovers.

The chat page talks to the shell only through the browser-side contract
(`shell:open`, `shell:focused`, the handshake, and a clicked link's
`shell:open-link`); the shell calls the chat only to post the
messages its manifest registers for (`minds:focus-chat`,
`onboarding:show-new-chat-pointer`).

The chat has no link code of its own: a click on a message's link follows the
app contract's link rule, as a click in any app does. Rendering a message
(`frontend/src/markdown.ts`) only says what each link names: an absolute path
becomes the file's `file:` URL, which the shell opens in Files
(`open:file`); a local address (`localhost`, `127.0.0.1`, `[::1]`,
`*.localhost`) the shell opens as the window of the app on whose
`<label>.localhost` host or registered port it is, or else in the workspace's
browser; an address on the workspace's share domain it opens as that app's
window; an external web, mail, phone, or custom-scheme (`slack:`) link it
hands to the app of the workspace registered for it, or else opens in the
user's own browser or the app of their system the link belongs to; and a
relative path, a fragment, a file and line (`q4.md:12`), a host and port
with no scheme (`localhost:3000/app`), or another of the browser's own schemes
is unwrapped to its text. A chat with no shell above it (opened on its
own, or in a chat root opened on its own, which hands its pages no handshake)
leaves its links to the browser, which opens a web, mail, or phone link in a new
tab, hands a custom-scheme link to the app it belongs to, and does nothing for
a file link: a browser does not follow a `file:` link from a web page.
Sends are reported to the shell's client-activity route so agents can
attribute a request to a client, each saying whether its sender is the
workspace's owner, a provider sign-in or removal and the first
run's provider page shown or left to its provider-activity route (the kind of
provider and how many accounts are connected, and for a sign-in or removal the
account's number among its lane's and whether its credential is a
subscription's or an API key, never an account's id or name;
`client_activity.py`, desktop contracts.md section 5.1), a message that picks a
suggestion of the first conversation to its first-chat-activity route (the
suggestion's fixed id, never its words), and the app asks the
shell for windows,
through one client of the `workspace_layout` library that asks as the chat app
(`shell_client.py`), which the send routes, the auto-open reactor, and the
focus-chat route share. A chat's status (`ChatStatus` in
`primitives.py`: working, background, idle, attention, stopped, interrupted, or
error) comes from its active agent's activity state, a pending permission
request, the lifecycle, and the chat's pending background tasks, and rides the
`chats_updated` snapshots the chat root's list draws its status dots from. The
first that holds wins: interrupted (the agent's process died mid-turn and no
message has reached it since), stopped, attention, working, background, idle; a
chat switching agents is working, or error once the switch failed.

A chat is busy when its agent will resume on its own: a turn is in flight, or a
background task is pending whose completion starts one. The pending tasks are
one marker file each under `data/.apps/chat/background_tasks/<chat-id>/`,
written by `system/scripts/workspace_bare_scripts/run_in_background.py` and by Claude's Stop hook, and
read through the `system/libs/chat_background_tasks` library (`background_tasks.py`
here wraps it, and creates the directory's root at startup so the shell's avatar
can watch it). A poller of its own reads each chat's directory, keyed by the
agent the chat runs on, re-reads it when its entries change, and rechecks the
pids of every chat with markers on each pass, so a killed runner returns its
chat to idle within a second. In a chat whose transcript this app is tailing
(one a page has shown, or that the app has sent to, interrupted or switched),
the Claude watcher removes a Claude task's marker once the transcript's
`<task-notification>` reports the task completed, failed or killed: a turn the
user interrupts, or one that fails, runs no Stop hook, and the finished task
would otherwise read as pending until the next Stop or Claude's exit, as it
still does in a chat the app is not tailing. With no turn in flight the removal
waits for the turn the notice starts and goes out with it, so the chat goes from
`background` to `working` without reading idle in between; a notice that starts
no turn (a task stopped from Claude's `/tasks`) ends the wait three poller passes
later. A busy chat with no turn in flight
is `background`: the rail draws a dashed ring that turns slowly, and the status
row at the end of the transcript adds a line, "Waiting on N background tasks", that opens
into one row per task. Each snapshot's `active_agent` carries `is_busy` and
`background_tasks`; `GET /api/agents` carries each agent's `chat_id`,
`is_busy` and its chat's `background_tasks` (the active agent's only), which is
what `background_tasks.py list` and `is-busy` ask first. `is_busy` counts a turn
in flight, which only this app knows: the script's fallback to the marker files
sees the tasks alone. The listing is a fresh discovery by default;
`?tracked=true` answers from the agent list this app already follows, with no
discovery, and 503 until it has read it once. The poller is not the only reader:
the recompute that sees a turn end reads its chat's markers before it publishes
the end (the Stop hook writes them before mngr clears the `active` marker), so a
turn that ends to wait reads `background` at once, never `idle` first. A turn
whose final message is in the transcript while `active` is still down reads as
closing: busy and `working`, with no activity on the strip, until the marker
goes; the poller rechecks a closing turn on every pass, since that removal is
the only sign of its end. The tasks
are the chat's, so a handoff moves nothing: the successor reads the same
directory. A recurrence of a recurring chat (below) ends the chat's runners and
removes their markers before it stops the previous agent, so no task of one
run reports to the next. A switch stops the agent, which ends its tasks: the harness's own end
unreported, while the runner reports how its command ended to the chat. The
handoff prompt tells the successor which was which, and Claude Code itself tells
a Claude that resumes after a restart (a rebind, or any other) which of its own
tasks the restart stopped. A runner stopped before it reported (Imbue Studio
ending a chat's commands, a restart) leaves a marker whose runner is dead: after
the next message the app delivers to that chat it sends a background-task report
naming those commands, which no report will ever cover, and removes their
markers. The memory prioritizer treats a chat waiting
on one of the harness's own tasks as mid-turn; one waiting only on runner
commands ages as an idle chat does, since its runner outlives a shed of the
agent's process and its report revives the chat.

A chat is a sequence of agent transcripts run by one agent at a time
(`docs/system/blueprint/chat-agent-split/`); its id is its first agent's id, a
`ChatId` in code (`primitives.py`), and every agent this app creates carries it
as `MINDS_CHAT_ID` in its environment. A chat that has run on several agents
has a record under `data/.apps/chat/chats/<chat-id>/record.json`
(`chat_records.py`) naming its agents in order; every other agent is a chat of
its own. The agent manager resolves every chat through the records: the chat
list shows one chat per record, from its active agent, and never an archived
member; stop, start, rename, and status act on the active agent, and
destroy names every member. The read routes go through `chat_transcript.py`,
the chat's transcript as its agents' segments in order with an `agent_switch`
marker between them: an archived segment is read through its harness's
`TranscriptLoader` (the watcher without the watching), loaded on the first read
that reaches into it and dropped with the chat, and every event on the wire
carries its `agent_id`.

A chat page loads its transcript from `GET /api/chats/<chat-id>/events` and
follows it on `GET /api/chats/<chat-id>/stream`, which carries each new event
once and buffers nothing, so the route stays the source of truth: when the
chat's turn ends, and when the page is shown again, the page asks the route
what follows its last event, appends what the stream did not deliver, and
reloads the transcript when an event is missing further up. The stream also
carries `assistant_draft` frames (`reply_drafts.py`): Claude writes a reply to
its session file only once the text block is finished, so while a page
streams a chat and reports it shown and focused (its presence, below), and a
Claude turn is in flight (its `active` marker), the app
reads the reply being written off the agent's terminal pane three times a
second, through mngr's `stream_snapshot` converter
(`harnesses/claude/reply_draft.py`), and sends what changed:
`{"type": "assistant_draft", "agent_id", "after_event_id", "text"}`. It reads
only a reply Claude is still writing: Claude keeps finished replies on screen
(the previous turn's, and this turn's above its tool calls), and the converter
reports none once a tool call, the end of the turn or the next message is
drawn under a reply, so the app sends no draft then. The page shows the draft
while `after_event_id` is still the last event it holds, so the reply landing
replaces it at once; an empty `text` clears it. It shows where the reply will
land: while a step is open, as that step's caption (or at the end of its work,
when the step is expanded), and otherwise as a bubble at the end of the agent's
output (see the stretch layout below). A step left open from an earlier turn
takes it only once the agent works in it again in the new turn. A draft that
matches a reply the transcript already holds is never sent. The terminal's
rendering loses heading levels and code-fence languages, which the landed
reply restores, and numbers a list `1. 2. 3.` however the reply numbered it,
which the match ignores. Codex also writes an agent message
to its rollout only once it is finished; its draft comes from the
`item/agentMessage/delta` notifications the agent's live app-server connection
already receives (`harnesses/codex/reply_stream.py`), and is dropped once the
rollout holds the message's id. Pi records an assistant message only on
`message_end`; mngr's pi lifecycle extension writes the text pi has streamed
so far to `pi_reply_draft` in the agent's state dir, which the watcher reads.
Antigravity writes a planner step's text into its row while the step is still
generating; the watcher takes the newest such row as the draft and drops it
in the scan that sees the row settle. A chat in the background (no page, a hidden
or unfocused window, or a frame the chat root keeps loaded out of sight) is
never read.

`harnesses/grok/` reads a Grok Build agent's transcript from mngr's common
transcript, `events/grok/common_transcript/events.jsonl` in the agent's state
dir, not from grok's own session files, which hold no tool results, times or
ids. mngr writes a message there once grok has finished it, so a grok turn in
flight shows no draft, and its dot follows mngr's lifecycle and `active`
marker. A tool call reads as running from when mngr writes it, as its tool
starts, until its result lands, and the text grok writes with the call, which
comes as the tool ends, goes in above the call. Each subagent session is a
conversation of its own behind its `Task` call's card, which reads as running
from when mngr writes the call, as the subagent starts, and links to that
conversation once the call's result names it. The calls a cancelled
turn left without a result read "Interrupted.", a call a permission rule denied
reads "Denied by a workspace rule.", one a workspace guard refused reads
"Blocked by a workspace guard: " and the reason the guards recorded in
`grok_policy_refusals.jsonl` in the agent's state dir, less that reason's own
leading "Blocked:", and any other call grok
gave no result for reads "Grok gave no result for this call.". A failed turn
reads as an error message carrying grok's details: its `rate_limit` as a
usage-limit error when the details say the usage limit was hit, as a rate-limit
error otherwise, and its `authentication_failed` as a sign-in error.

Every `/events` read also carries `history_missing`: whether a segment read so
far holds history that existed and is gone. For Claude that is a session the
agent ran whose file a scan cannot find while mngr's raw copy
(`logs/claude_transcript/events.jsonl` in the agent's state dir) holds it;
Claude deletes a session file left unwritten past `cleanupPeriodDays`, and a
session not written yet has no lines in the raw copy, so a new chat is never
flagged. The page shows a strip above the transcript (in an empty chat, in
place of the ready line) until a read reports it false.

A handoff (`chat_handoffs.py`) is how a chat moves to another harness:
`POST /api/chats/<chat-id>/handoff` with an `account_id` and the message typed
for the new agent. The chat app stops the current agent's turn and hands its
queue back (draining), asks the agent for a summary through the
`handoff-summary` skill unless a fresh one exists (summarizing), then archives
it under `archived-<seq>-<name>-<id>` with one `mngr rename`, stops it while it
creates the successor under a pre-minted id with the chat's name, the account's
binding and `chat_id`/`chat_seq` labels, carrying no message of its own, and
records the retiring segment's length once the stop is done (switching); the prompt filled in from
`.agents/shared/references/continue-chat.md` follows through the send path. The
switch stops the retiring agent whatever its tracked state reads, and the app stops
any member whose entry has ended that the observe stream reports running. The
prompt carries the summary in full when it is 64 KB or under
(`INLINE_SUMMARY_MAX_BYTES`) and otherwise only its path, which the successor is
told to read before anything else. Every step is recorded on the chat record's `handoff` entry and
re-checked against mngr's state, so a restart of the app resumes an unfinished
handoff where it stopped. While a chat converges it stays listed as
`working` from the retiring agent; stop, start, rename, interrupt, the queue
actions, and the model change answer 409; a send is held (202, `{"status":
"held"}`) and delivered to the successor in order once it runs; destroy
proceeds. Once a handoff has landed (the successor is the chat's last member and
only the prompt and the held sends are left to deliver), the snapshot's `handoff`
says so (`has_landed`), the chat is listed with the successor's own status, the
page shows that agent's activity and its Stop, and an interrupt waits (up to
`LANDED_SWITCH_WAIT_TIMEOUT_SECONDS`) for the deliveries to finish rather than
answering 409, so its restart cannot race one. `POST .../handoff/cancel` calls it off before switching begins and
returns the confirming message for the composer; a step that fails past the
point of no return -- the create, the model pick, a delivery, or one mngr
refuses -- leaves the chat in the `failed` phase with the reason and the step
(`failed_step`), and `POST .../handoff/retry` with an `account_id` runs that
step again, keeping the pre-minted id so a successor an earlier attempt made is
adopted rather than made twice. A retry may name another account until the
successor is the chat's own agent; after that only the account it moved to. A
worker's handoff (an agent labelled `agent_created=true`) keeps it a worker: its
successor is built from the `worker` template, runs in place in the retiring
worker's worktree (`--transfer none --source :<worktree>`), carries its
`agent_created`, `lead_agent`, `lead_agent_id` and `runtime_dir` labels, and is
not `user_created`. The prompt also names the account the chat left and the
workers the chat launched that still run on it (`account_switch_note.py`), with
the launch-task command that moves each. The
event fan-out and the SSE streams are keyed by chat id, so an open page follows
the chat through the switch and sees the node live. A successor's events reach
the stream only once the record lists it: the switch's marker, then what the
successor wrote meanwhile, in the order a read of the chat has them. The summaries and prompts live
beside the record under `data/.apps/chat/chats/<chat-id>/`.

A rebind (`chat_rebinds.py`) is how a chat changes account on its own harness
and lane: the same route, dispatched on the target account's harness and lane
(the answer's `kind` says which it was). The chat app drains the agent's queue
as a handoff does, then stops the agent, repoints its binding in its own state
dir (the harness's account binding, `harnesses/<harness>/account_binding.py`:
the `CLAUDE_CONFIG_DIR` line of its env file for claude, after moving the chat's
session files into the new account's folder so `claude --resume` and the
watcher still find them; the credential symlink for codex, pi, and antigravity),
rewrites its `account` label, starts it again with `mngr start --no-resume`,
applies the model picked for it if one was, and once it is up tells it where it
runs now before delivering the held messages: an `<account-switch-note>` naming
both accounts and the chat's workers still on the one it left, which the page
shows as a notice (`account_switch_note.py`). The agent, its transcript, its tk steps, and, unless another model was
picked, its model settings stay; the record's `rebind` entry carries the state
through a restart of the app, and a rebind on a one-agent chat drops the record
again when it completes. There is no cancel (the agent restarts as soon as the
switch is carried out: by the armed switch's next message, or, from a failed
turn's card, once the account is picked); a failed start or a model pick the
agent cannot take leaves the chat in the `failed` phase, and the retry offers
the accounts of the same harness and lane.
`harnesses/binding.py`'s `REBIND_VERIFIED_HARNESSES` names the harnesses a chat
may be rebound on; a same-lane target on any other harness is a handoff. Grok
is not among them: mngr copies an account's consent answers into a grok agent
only when it provisions one.

The page drives both from the composer's provider menu: pressing an account on
another harness opens the switch dialog ("Switch to Codex?"), which takes the
model the successor runs on. "Switch this chat" arms the switch: a strip above
the composer says what the next message does, the model bar reads as the
target, and the send button reads "Switch and send" and carries the switch out
with the typed message as the first the chat sends after it, with no second
confirmation. "Start a new chat" opens a chat on that account and model
instead, with the draft moved over. Pressing an account on the chat's own
harness and lane (a rebind) asks nothing: the agent keeps its conversation and,
by default, its model, so the press arms the switch at once and the next
message carries it out. The strip's Change (and the model bar's Model row)
opens the dialog's rebind variant, whose picker starts from "Keep the current
model", for changing account and model in one switch. A chat that has had no
user turn skips the dialog too: it switches at once, with no summary and no
handoff prompt, since there is nothing to hand over. Only a switch that will
write a summary asks. A press that lands before a new chat's transcript has
loaded waits for that load before deciding. The strip, the "Switch and send"
button and the model bar's "next" mark show only while the next send is what
carries the switch out: once its message is sent the chip names the target,
unmarked, until the new agent reports its model, and a failed switch leaves it
on the agent the chat still runs on.
While the chat converges the held messages render from the snapshot's
`handoff.held_sends`, which keeps listing each one the switch has delivered
until the switch is done, so a message stays on the page until its turn is in
the transcript (each carries the display decision its text would get in
the transcript, so a held background-task report shows as its notice; the
message the user switched with stands down once the `agent_switch` marker
carrying it is on the transcript, where it renders as the successor's opening
bubble), one node in the transcript is the one place that shows the switch's
progress: its phase while it runs ("Wrapping up with Claude Code...", "Claude
Code is writing a summary...", "Starting Codex...", or "Restarting Claude Code
on Anthropic 2..." for a rebind; "Starting Codex..." throughout for a fresh
start), then "Handed off from Claude Code to Codex", expandable to the summary
turn and the handoff prompt, with a rule under it once the switch has landed (a
fresh start, which asked for no summary and sent no prompt, and a rebind leave
no node once they have landed). The status row shows nothing until the
switch lands, the placeholder says where a message typed
meanwhile goes, the model chip names the target (the picked model, else the
harness) until the switch lands, and for a handoff the Stop button is "Cancel switch" until
the old agent is stopped; a failed start or a model pick the successor cannot
take shows its reason over the composer with a retry (on any signed-in account
after a handoff, on the same harness and lane after a rebind) and "Start a new
chat instead". The verbs the app refuses meanwhile answer 409 with a detail
written for the user, which the page shows as is.

Where a recurrence of a recurring chat (below) begins, the `agent_switch`
marker carries `recurrence_start`, `{"recurrence": <number>, "started_at":
<ISO 8601>}`, and the page draws a divider across the conversation, "Recurrence
3" and the time it began in the user's locale
(`frontend/src/views/recurrence-divider.ts`). The app decides where, from the
labels of the chat's agents (`chat_transcript.py`), as it reads the chat, and an
open page gets that read from the marker on as the next agent is adopted: walking the agents in order and
carrying the recurrence id forward, an agent whose `recurrence_id` differs
from the one carried begins a recurrence, numbered from its own
`recurrence_seq` and timed from the start of its entry in the record, which is
when that agent took its opening message (below). An agent
with no id belongs to the recurrence before it, a switch inside a recurrence
keeps the id and draws no divider, and the chat's first agent draws none. The
page's two rules that carry a step across a switch (a step in progress moves
into the next agent's section, and steps never started wait at the chat's tail)
stop at a divider.

A handoff's successor is created silent: its model pick is applied first
(`POST /api/chats/<chat-id>/handoff` takes `model`), then the handoff prompt
goes to it through the send path, then the held messages. A held message the
agent refuses before anything is typed, for a reason that can clear by itself (an
input box not drawn yet, a harness not taking messages yet), is tried again for a
few minutes, since nobody is at a composer to retry it. A rebind's pick is
applied the same way once the agent is back on the new account, retried for a
while since `mngr start` does not wait for the harness to come up. A new chat
created with a pick (`POST /api/chats/create` takes `model` too) is set up the
same way. `GET /api/accounts/<account-id>/model-options` is where the dialog
gets the target account's models, for a handoff's successor and a rebound agent
alike: the catalog for a static harness, for codex the options an agent of
the account was last offered, for antigravity the models the account's own
agy lists, and for Grok Build the Grok models of the list `grok models` leaves in
the account folder. An antigravity pick is typed into the agent as
`/model <slug>` by the same worker that delivers its held messages, once no turn
is open, so a pick made mid-turn takes effect when that turn ends. A Grok Build
pick works the same way as `/model <id>` and `/effort <level>`, each typed alone
and ahead of the held messages; one the agent's `model_state.json` already
records is not typed. A grok chat's picker offers the Grok models grok lists for
the agent's account (the ids starting `grok-`), with the efforts `/effort` takes
for each, from the model cache in the agent's grok home
(`agent-host/models_cache.json`); until that cache lists one it offers the
built-in model list of the grok binary the workspace pins
(`harnesses/grok/binary_default_models_v<version>.json`). The other models a
Cursor sign-in lists (Auto, Composer, Claude, GPT, Gemini and others) are not
offered, and neither is a Grok model whose id is also its name, since grok's
composer opens its own model picker for `/model <id>` there; a live model the
picker does not list shows in the bar with its one effort but is not offered.

The send route is also how anything inside the workspace messages a chat:
`system/scripts/message_chat.py` posts to it by chat id (the browser app's
wake-ups, a lead's replies to a worker, and the
`<background-task-report>` that `system/scripts/workspace_bare_scripts/run_in_background.py` sends when
a command it ran exits, which the page shows as a one-line notice) and falls back
to `mngr message` only when the chat app cannot be reached or does not know the
chat. A send that names no client (no `client_id` or `desktop_id`) posts no
client-activity report. The route answers 503 until
the agent list has been read from mngr once, so a send during the app's first
seconds is retried rather than mistaken for an unknown chat. See `docs/system/blueprint/chat-agent-split/`.

A client outside the workspace cannot call the send route, since the app admits
a request from no other site. The manifest names the route as
`chat_message_path` (`/api/chats/{chat_id}/message`), and the shell's workspace
route `POST /api/workspace/chats/<chat-id>/message` passes the owner's message
there with the identity the request arrived under; the hosted web client tells
an agent the verdict on a permission request that way.

A send naming its send-time id (`message_id`) goes through `send_ledger.py`: a
page whose request got no answer sends it again under the same id, marked
`is_repeat`, and the repeat gets the first send's answer, a refusal included
(waiting for it while it is still under way, and answered 503
`submission_unconfirmed` if it still is), rather than a second delivery. A
Try again under the same id gets a taken send's answer, but is sent afresh after a
refusal. A page whose request still gets no answer cannot know whether the chat
app took it, and the chat app is out of its reach, so nothing sends it again: its
notice says the message may not have been delivered, and its Send again repeats
the id.

What fails on a chat is told in that chat, in a notice over its composer
(`views/ComposerNotice.ts`), never in a dialog or a page-wide toast, since the
person may be looking at another chat by the time it lands: a refused or
unanswered send in each of its forms, a switch or its cancel, Stop and the model
menu's Stop agent, a refused model pick, a queued message's Send now, nudge or
restart, an attachment that did not upload, pasted text that could not be put
back. One sentence, its "See details", the case's ways forward (Try again, Send
again, Restart, Turn on Source view, Start a new chat, Choose a provider) and,
for a failure that owes help, "Ask an agent to fix this" (or "Report a bug"
where the ask would meet what failed). The composer keeps one per chat: it stays
with its chat while the page shows another, a newer one replaces it, and a send
that lands in the chat or its dismiss control closes it. A message the composer
holds back on purpose (a slash command chat does not take, `/login`) gets the
same notice in a neutral tone. What could not be drawn shows the shared in-page failure
state (`FailureState`) in its place, with its own way out: a chat whose create
failed (Try again, or Choose a provider, beside Remove this chat), a transcript
or side conversation that could not load (Try again), a chat that is gone or has
nothing to show yet, the provider list, the switch dialog's models, and Source
view's own start of a stopped agent (a press of its Start agent that fails is
told over the composer). A transcript already on screen that could not be
refreshed keeps a banner above it instead.

A send mngr reports `agent_not_found` (the agent moved) or `not_submitted`
(Claude never took it, and mngr cleared it from the input box) is sent again
once, by discovery or at the same place. One the agent is not accepting yet
(`not_ready`), or whose host is too loaded to say (`state_unknown`), typed
nothing, so it is tried again after 1, 2 and 4 seconds before it fails. One for
an agent that was down and would not start (`agent_unreachable`) typed nothing
either, and is tried once more. One mngr could not confirm
(`submission_unconfirmed`), or failed in a way it could not classify
(`unknown`), may or may not have arrived; not sending one that never arrived is
worse than sending it twice, so it is sent again once at the same place, and
the route answers a send that then lands `{"status": "resent"}` (as the ledger
answers its repeats). The page shows "Sent again" under the message, with a "?" saying the agent may see it twice,
and folds a second copy that reaches the transcript into that line
(`frontend/src/models/ResentSends.ts`). A send still unconfirmed the second
time is not sent a third: its failure gets the "Couldn't confirm your message
arrived" notice. Antigravity's flush, which sends again a block it did not see
land on its own later pass, asks for no such repeat
(`is_resent_when_unsure=False`). A stop of the agent ends all of these repeats:
Stop hands the in-flight message back to the composer, so nothing more is sent.
Since mngr counts a Claude message as delivered once Claude shows it, which
during its startup hooks is before it is written down, the chat app keeps each
delivered Claude send until the agent's process ends: when the process exits
(lifecycle `DONE`, a crash or a kill), the sends made after the last user
message its final transcript recorded are sent again, once. This goes by
recording order, not by text, since Claude records messages in the order it
took them but in its own words (a bash-mode command, a notice, queued messages
merged into one turn); a user message with no timestamp counts as recorded
after every send. The cost is that of two messages taken together, a crash
between recording them loses the second. A deliberate stop, Stop taking the
turn back, the agent's removal, or half an hour lets them go.

The intake route is how a text enters a chat from outside a chat page
(`docs/system/blueprint/post-launch-paths/`): `POST /api/chats/intake` takes the
text, how the receiving chat is chosen (`target`: `new_chat`, `main_chat` (the
main chat, else the most recently messaged chat, else a new one; the desktop launcher's Enter), `current_chat` from
the `window_path` the text was typed into, else the main chat, else the most recently messaged chat;
`chat_selector`, the one chat there is or the user's pick; `lounge`, the chat
titled Lounge, made as a room when there is none; `app_chat`, the chat labelled `app_chat` with the `app`'s
registered name, else the one titled "<app_display_name> Chat" by the rule a
create refuses a taken name by (`naming.py`'s `is_name_conflict`: canonical
forms compared case-insensitively, so "docs chat" is found rather than refused),
made with that title and label on the default account when there is none (a
window's "Chat about this app", which sends no text; the intake is held with a
`hint` the root puts on the composer); with a text, `app_chat` is an ask from a
page of an app (a failure's "Ask an agent to fix this"), whose text the shell
wrote whole (`workspace_ui`'s
`assistRequest`: the assist command first, since a chat runs a command only at
the start of its message, then the app and window the ask was pressed in), so
the chat takes it as it arrived and the agent runs the workspace's assist flow,
which also reports a fault in built-in code to Imbue (like any command, it
reaches the agent without a visitor's `[from: <name>]` prefix, its sender
recorded in the annotation alone): that same chat about the `app` takes the text as a message
when it is an agent chat, has it held for its page while its create is still
running (the root sends it when the agent is up by the time it applies the
intake, else leaves it in the chat's composer, unsent), and is
created with it as its first message on the default account when there is none
(under the app chat's title and label, never auto-named), and the `main_chat`
rules apply instead when it is a room, is awaiting its first send or was left by
a failed create, nothing is signed in, the text is a draft and there is no such
chat, or the create is refused; or `chat` with a `chat_id`),
and whether the text is sent or drafted (`is_draft`), plus the sender's
`client_id` and `desktop_id` for the shell's activity log. The chat's manifest
declares the desktop's `main`, `new`, `send`, `draft`, `lounge`, and `app-chat`
launch paths as POSTs onto it with those fields preset, so the launcher's
rows, the Getting Started tiles, the avatar dialog's "Design your own...", a click on
a person in the tray, a page's ask, and `workspace-layout open chat --launch new --param
message=...` all arrive here through the shell. The route
answers the pure path the shell opens or navigates a window at: `/?chat=<id>` for
a send or a create it finished on the server (a send is delivered in the
background unless `is_delivery_awaited`), `/?chat=<id>&intake=<token>` for a
draft or a first message the page has to finish, and `/?intake=<token>` for a
choice. A text sent to a chat whose first agent is still being created (the main
chat in the seconds after its owner leaves the first run's provider page, which
starts that agent) is kept for the agent as a send from the chat's own page is:
it is listed on the chat's provisional record, every page shows it, the agent
receives it as it lands, and the route answers `/?chat=<id>`. Applying a pending
intake does the same for a chat whose create began after the intake was held.
A pending intake (`chat_intakes.py`) is held in memory under its one-time
token for fifteen minutes: `GET /api/chats/intakes/<token>` says what the root has
to do, `POST /api/chats/intakes/<token>/apply` (with the picked `chat_id` when a
pick was needed) consumes it and answers the chat plus either `composer_text` or
`first_message`, and `DELETE` drops it. A `new_chat` intake with nothing signed in,
or a draft into a new chat, mints an unseeded provisional chat in the
`awaiting_first_send` phase ("Chat N", the intake's account or none, no record, so a
restart of this app drops it); its page shows an empty conversation over the
composer, and its first send launches it as a seeded chat's does.

An element reference (the right-click menu's description of an element,
`docs/system/blueprint/element-reference-menu/`) enters a composer as an
attachment: the reference travels as a fenced `json` block in a draft's text
until it reaches a chat, and `models/elementReferences.ts` takes each block out
wherever a draft enters a composer (`prependToComposer`: the root applying a
pending intake or drafting from its rail, a chat page drafting from its own menu)
and uploads it as a `REF-<id>.json` file through the ordinary `/api/uploads`
path, so the composer shows a chip and the sent message names the file on its
"See attachment here:" line. Ready attachments are persisted to localStorage
beside the draft text, so a chip survives a reload and a page finds what the
root staged for it before it loaded. Every chat page and the root draw the
element context menu; a chat page drafts into its own composer, the root into
the selected chat's (else through the shell), and a sub-agent view through the
shell, its `shell:draft-text` relayed by the root.

A long paste enters a composer as an attachment too (`models/pastedText.ts`):
a paste of at least 4,000 characters or 80 lines is uploaded as a
`pasted-text-<n>.txt` file instead of going into the box, so the draft stays
short enough to read and edit and the agent opens the whole text from the file
the sent message names, whatever its harness. The file is the chat's own
content, so it goes to the chat's own folder
(`data/.apps/chat/chats/<chat-id>/uploads/`, through
`/api/chats/<chat-id>/uploads`) rather than the workspace's `data/uploads/`,
and the chat's destroy removes it with the rest of the chat. Its chip
says "Pasted text, N lines", and its "Paste as text" button puts the text back
where the caret is (read from memory, or from the uploaded copy after a
reload) and deletes the upload. A pasted image is still attached as an image,
and a shorter paste stays text. The sent bubble names the paste by its file
name, a link that opens it in Files.

The composer's "+" (`views/ComposerAddMenu.ts`) opens a small menu above it.
"Connect your data" sends the chat's agent "Can you help me connect my data?"
(`CONNECT_DATA_REQUEST_TEXT` in `system/libs/workspace_ui/src/onboarding_pointers.ts`),
as a picked suggestion is sent (`submitSuggestion`): with a draft in the composer,
the draft goes too, on the line above, and so do attached files. It is left out of
a room, where a message reaches an agent only when it tags one. "Attach files"
opens the file picker; a paste or a drop of files on the chat attaches them
without it.

The create route is likewise how a chat is made from outside the chat page:
`message_chat.py --create` posts to `/api/chats/create` (the Imbue Studio app's assist
and update chats go through it, run inside the workspace by `mngr exec`). Beside
`name`, `account_id`, and `message`, the request takes `labels` for the chat's
agent (`auto_open=true` has the shell surface its window; the labels the app sets
itself are refused) and `should_wait`, which holds the answer until `mngr create`
has finished: the chat's identity when it landed, a 500 carrying the create's own
reason when it failed (a chat deleted while it is being created is answered so as
soon as its create ends), a 504 if it is still running at the wait's ceiling. The
script falls back to a plain `mngr create --template chat` on the send's terms
plus one of its own: a chat app that cannot be reached, one with no create
route, and one whose create route predates these fields, which it tells apart by
the 400 naming the field it does not know (a workspace that has taken a template
update and has not restarted its chat app yet).

A **recurring chat** is one chat that a program starts over, again and again,
in place (`chat_recurrences.py`; the design is `specs/recurring-chats/spec.md`
in the mngr repo). Each run is a **recurrence**: a new agent in the same chat,
built from the program's recipe and holding none of the earlier runs' context,
while the chat keeps its id, title, URL, window and settings, and the earlier
runs stay readable above a divider. A program names its chat by a **key** it
chooses (a routine's is `routine:<id>`, the updates' is `update`; lower-case
letters, digits, `:`, `-`, `_` and `.`, at most 128), and nothing on the chat
itself says it is recurring. `POST /api/recurring-chats/<key>/recurrences`
(the routines library, and `message_chat.py --recurrence-key`) takes a
`recipe` (`title`, `template`, `chat` or `automation`, and `labels`, none of
them one the app sets itself), the `opening_message`, delivered as written, a
`request_id`, and optionally `interrupt`, `account` and `adopt_chat_id`. A key
with no chat gets one, created as any chat is but from the recipe with the
opening message as its first message, and that is recurrence 1 once the agent
has taken the message (below). A key with a chat has its agent replaced: the call is written
down as in flight on the key and on the chat's record (the chat converges, and
a send is held, as in a handoff), the previous agent is stopped, the requests
it left pending are written into the call (below), the previous agent, when it
holds the chat's name, is renamed aside, and the next agent is created under the
chat's name with the recipe's template and labels and the chat's settings,
given the previous agent's model, effort and fast mode when it runs on the same
harness, and sent the opening message. The agent has taken it once its
transcript shows a user turn carrying it, compared word for word whatever the
spacing (Claude records a slash command as `/name args`); mngr's report that it
delivered the message is not enough, since mngr reports a slash command Claude
rejected as delivered too. The call waits for that turn for
`OPENING_ACCEPTANCE_SECONDS` (two minutes) after the delivery
(`chat_recurrences.py`), and once it shows, the call commits: the previous
agent gets its archival name and labels, the record gains the next agent, and
the key's count goes up. An archival mngr refuses holds nothing: the commit
goes on, and the agent, which the record now lists as ended, is archived under
the record's archival name by whatever next holds the key: a call that commits,
after its answer and its work after the commit; a settle, before it lets go of
the key; or the app's next start, which holds the key while it archives. A
failure there is logged and stops nothing. Only what holds the key archives, so
a call's own answer waits on no archival, and a call arriving meanwhile is
refused `converging`. An agent already under its archival name without the
`archived_at` label gets its archival labels with `mngr label`, since mngr
renames nothing, and so sets no label, when the name does not change.
The recurrence began at the time the harness wrote on that turn, or, for a
turn that carries none, when the chat app read the transcript and found the
turn (the call's look while it waits, or the settle's read after a restart),
which the record's entry, the key's `started_at` and the
divider all carry, also for a commit finished after a restart. A key's first call
writes no record, since a chat of one agent has none: it keeps that time as the
key's `started_at`, and the record the chat gets at its first switch begins its
first agent there, where an ordinary chat's begins when mngr created the agent.
The call answers `200` `started` then, with
`chat_id`, `agent_id`, `recurrence`, `recurrence_id`, `is_chat_created`,
`is_busy_replaced`, `opening_event_id` (the switch that opens the recurrence,
as the live stream finds it in the chat's transcript, which a commit whose
record could not move yet names before the transcript holds it; null for
recurrence 1 and for a next agent no listed agent precedes, whose reader starts
at the transcript's beginning),
`name` and `display_name`. After the answer the held sends are delivered,
except one that is wholly a background task's report, which belongs to the
previous recurrence and is dropped; the chat's window is raised (below); the
workers of the chat's archived agents are stopped; and old recurrences are
pruned. None of these can fail the call, and the call holds the key until they
have returned: another call arriving meanwhile is refused `converging`, and a
repeat gets the answer already given.

A call is refused before anything is touched (`409`, `refused`, with a `reason`
and a `detail`): `room` for a chat switched into a room; `converging` for a
chat in a switch (a handoff or a rebind, a failed handoff waiting on the user,
a restart of the chat's agent that a request asked for, whose `detail` is "The chat's agent is being
restarted. Ask again once it is up.", or another call on the key); `busy` for a chat that is working, in the
background or waiting on a permission request, unless the call `interrupt`s
it; `signed_out`, `account_unavailable` or `no_account` when the account the
next agent would run on is not signed in (the chat's own, unless the call
names another, which then becomes the chat's); `not_adoptable`; and
`unavailable` on a secondary instance or for a pointer file this build cannot
read or write. A call that fails after that (`502`, `failed`, the reason in
`detail`), an agent that has not taken the opening message by the end of the
wait included, is undone. A key's first call then leaves no chat and no entry
and keeps no answer, so its repeat creates the chat again; a later call is
undone in reverse (the next agent destroyed, the previous one renamed back, the
call cleared), so the chat stays on its previous recurrence, stopped; an undo that fails leaves the call in flight.
What a call leaves in flight (an undo that failed, a commit that could not write
the record or the pointer file) is finished by one settle, which reads the
pointer file, the chat's record and mngr and nothing this app kept in memory,
so it ends the call the same way whichever process runs it: at the app's next
start, or before the
key's next call is taken in, which is refused `converging` while the settle
still cannot finish, or `unavailable` while the chat's record cannot be read (a
record this app could not read at its start is read again by each settle, and
taken in once it reads). A settle holds the key until the work after its commit
has returned: a repeat of the call it settles, whether it claimed the settle
itself or found it running, is answered at the settle's commit once that
commit has closed the key's entry, and another call arriving meanwhile is
refused `converging` and settles nothing itself; a call the key's entry no
longer names is left alone without touching an agent. A call answered `failed`
has its failure
written into the call in flight too, so the settle keeps it as the key's answer;
a failure that could not be written is not remembered, and a repeat then runs
the call again. A call answered `started` whose commit could not finish keeps
its entry in flight, and its repeat is answered by the settle: `started` once
the commit is finished. An error no step names, raised anywhere between
the call written in flight and the commit, is undone the same way, and the call
is answered with that error, the app's own `500`, which is not kept: a repeat
starts the call again. An undo that fails then is left in flight as above,
keeping no answer, and the caller still gets the error; the settle ends it by
what it finds, a next agent that took the opening message having started its
recurrence. A chat deleted under a call takes its key with it, and a next agent
the call could not destroy then is destroyed by the settle. A call on a key whose chat's active agent this
app does not track looks at a fresh listing of mngr's agents first. When it
does not show the active agent, the chat is gone for the key, whatever other
agents of it are listed: a recurring chat keeps no settings of its own, and
they live on its active agent. The entry is dropped and the old chat left as
it is, a repeat of the key's last request is `502` `failed`, and any other
call creates a chat. When it shows the active agent, only this app's view
lags: a call touches nothing and is answered `503`, as before the agent list
is read, and a repeat of a call answered `started` gets that answer from what
the key keeps of it (`503` too when what it keeps carries no names); so does
any call when mngr cannot be listed.
A key or a body the app cannot read is `400` `invalid` on every route; a call
this app's stop cut short, or that arrives while it stops, is `503`; and
before the agent list has been read once every route answers `503`. Calls on one key
run one at a time: a repeat of a request id gets the first call's answer,
waiting for it while it runs, and starts nothing; another request id while one
runs is refused `converging`. An undo that this app's own stop caused stores no
answer, so the caller's repeat starts the recurrence, and at its next start the
app finishes or undoes every call it finds in flight, a next agent whose
transcript shows the opening message taken by the same test having started its
recurrence; an undo finished there stores no answer either, except the failure
of a call that was answered `failed` before the stop with its undo stuck. Such
a call is always undone, even when its next agent took the opening message
after the call gave up on it: a call answered `failed` never becomes `started`.
A commit whose record already lists its next agent stands as the record has it,
even when mngr no longer lists that agent: the key's entry moves on, keeping
`started`, and the window is raised; the chat's active agent is then gone, so
the key's next call or `GET` finds the chat gone, as above.

A key with no chat may name an ordinary chat to take up, `adopt_chat_id`, which
the routines library passes for the chats routines had before they had keys
(`message_chat.py --adopt-chat` passes it too). An agent's chat the app lists, that no key points at and that is not the
main chat is entered under the key as recurrence 1 (or, when its agents carry
`recurrence_seq` already, under the highest number they carry) and then replaced; any other
chat the app lists is refused `not_adoptable`, one in a switch `converging`,
and an id that names no chat is ignored.

Every agent of a recurrence carries its **recurrence id**, `recurrence-`
followed by the id of the recurrence's first agent (so a chat's first is
`recurrence-<chat id>`), as the label `recurrence_id` and the variable
`MINDS_RECURRENCE_ID`, and its number as the label `recurrence_seq`, an agent
that a switch inside the recurrence creates included (`primitives.py` keeps
the names). Anything that tells one run from another matches on the id: tk
scopes a step by it (`system/vendor/tk/ticket`), so each recurrence starts with
no open steps while a switch inside one keeps them, and the update's run record
and lease carry it. Nothing else of one recurrence's work reaches the next:
the chat's background-task runners are ended before the previous agent stops
(above), the workers any of the chat's agents but the new one launched (their
`lead_agent_id` label), and every worker below them, are stopped after the
commit, deepest first, and the permission and secret requests the previous
recurrence left pending are noted on the key, so a message that later
announces the answer to one is dropped and its sender told it was delivered.
Which requests those are is decided when the previous agent is stopped: the
pending permission requests of every agent of its recurrence, and the chat's
pending secret requests, are written into the call in flight right after the
stop (a write that fails fails the call, which is undone), and the commit notes
that set and nothing else, a commit finished after a restart included, so a
request the next agent files before the commit is answered as usual.

The keys live in `data/.apps/chat/recurring_chats.json`, beside
`main_chat.json` (`recurring_chats.py`, version 1); only this app writes it,
whole, under its lock. For each key it holds the chat it points at (`chat_id`), the current
`recurrence` and when it `started_at`, the `last_request` and its answer (a
`started` one with the chat's `name` and `display_name` it was given under), the
call `in_flight` with what a restart needs to finish or undo it (with the
`abandoned_requests` its stop left pending, and the `failure` of a call
answered `failed` whose undo is stuck), and
`abandoned_requests`, the newest 64 pending requests a replaced recurrence
left. The app reads the file once, as it starts; when that read fails (a
version this build does not know, a file that is not JSON or does not fit),
the file is never overwritten, and all three routes answer `refused`
`unavailable` until the app restarts. `GET
/api/recurring-chats/<key>` answers the key's `chat_id`, `recurrence` and
`recurrence_id`, or `404` before its first recurrence has started and once its
chat is gone, dropping the entry then. `DELETE` removes the key and leaves the
chat as an ordinary chat (`200` whether or not the key had an entry, `409`
`converging` while a call runs), and deleting a recurring chat removes its key.
A chat keeps its `KEPT_RECURRENCES` most recent ended recurrences
(`recurrence_cleanup.py`; `None`, which keeps every one, as released): after a
commit the agents of every older recurrence that mngr still lists are
destroyed, and the record keeps their entries, which the transcript passes
over.

A chat can also open on turns no agent wrote, its seed (`chat_seed.py`): the
first chat of a new workspace and the main chat of a workspace updated from
before there was one, both below, and, in a workspace made by an earlier Imbue
Studio app, the onboarding conversation that app handed over. The turns are
written as the chat's first segment
(`data/.apps/chat/chats/<chat-id>/seed.jsonl`, read through the `seed`
pseudo-harness like any archived segment), the record names the seed as its
first member, and the chat is listed as a provisional chat in the
`awaiting_first_send` phase, its transcript on the page with a composer under
it. The chat's first real agent is launched either by the sign-in that gives
the page a provider (with nothing signed in, the chat's page asks for one, and
the sign-in launches the chat with no message) or by the user's first message,
when nothing has launched it yet; either way the agent joins the
record as the seed's successor with the `chat_id` and `chat_seq` labels a
handoff's successor carries. The agent receives the seeded
conversation ahead of the user's first words, as one message: the seed is a segment
this app renders from a file, not a transcript any harness could read, so an
agent handed the message alone could not tell what a reply like "1" picked out
of the options the last seeded turn offered. A launch by the first message
carries it in that message; a launch by the sign-in marks the seed as pending
on the record (`is_seed_pending`), and the first send since carries it
(`carry_pending_seed`), the seed counting as delivered only once the harness
took that send, so a send it refused or could not take yet leaves the
conversation for the next. A send the chat app kept while that launch's create
ran is the first send since, and carries it as the agent lands. The page strips that context block
and shows the user's own words alone (`prompt_with_context` in
`harnesses/message_display.py`). A message that is a slash command goes
out as typed, since a harness runs a command only when the slash leads the
message, and leaves a pending seed for the next message. The seed survives a restart of this app because
the record does; discarding the chat before its first send drops both.

A new workspace opens its own first chat, with no client asking (`first_boot_welcome.py`): the
bootstrap leaves `data/.state/chat/owes_welcome_chat` on a workspace's first boot, and this app,
once it has read its agent list, opens the first-run chat below and removes the file. A workspace
that already existed when it took this build is owed none. Where a chat already wears the main
chat's name, this app reads that as the chat having been opened, and removes the file.

**The first chat's handover.** A program inside the workspace can leave something for that first
chat after it was opened, or before: `POST /api/chats/first-chat-handover` takes
`{"turn_text": "...", "first_message": "..."}`, one assistant turn (markdown) and a message the
chat sends as the user's own when its first agent launches, either of which may be left out. The
installer posts one at the end of a workspace created with an app (`app-install install
--hand-over-to-first-chat`): a turn saying what the install came to, and `/install-app <url>`. The
answer is `{"outcome", "chat_id"}`:

- `taken`: the first-run chat is open and nobody has sent to it (it is the main chat, provisional,
  awaiting its first send). The turn is written after the chat's seeded turns, the start
  suggestions move under it, and the first message is kept beside the seed
  (`seed_first_message.txt`, below), where the launch of the chat's first agent sends it.
  `chat_id` names the chat. With the provider page already left, the chat is launched for the
  message at once, as a seed's first message launches one. A page that was already showing the
  chat reads the new turn when it next loads the transcript, which it does when the chat's first
  agent lands.
- `kept`: the chat is still owed (`data/.state/chat/owes_welcome_chat` is there). The handover is
  written beside it (`data/.state/chat/first_chat_handover.json`), so it outlives a restart of
  this app, and the chat is opened on it: the welcome, then the turn, with the first message held.
  A later handover replaces one that is kept.
- `not_taken`: anything else (somebody has sent to the first chat or its first agent has been
  launched, or the workspace has no first-run chat and is owed none). Nothing is changed, and the
  caller does something else with what it had.

The route answers only a program inside the workspace: a request a proxy stamped with an identity
header, the owner's included, is answered 403, so no page can call it. Like every create it
answers 503 until the agent list has been read from mngr once, and a body with neither field is a 400.

A seeded chat can hold a first message, a message it sends as the user's own
when its first agent launches (the installer's handover leaves `/install-app
<url>` for a workspace created with an app, so the agent's first turn sets
the app up). It is kept in a file of its own beside the seed
(`data/.apps/chat/chats/<chat-id>/seed_first_message.txt`), so it survives a
restart of this app before the launch, and the chat's record
stays the one a seed without it writes. A first-run chat's waits for the
provider page, below; with nothing signed in the chat waits like any
seeded chat, and the launch the sign-in makes sends it. Whoever launches the
chat first sends it: when the user signed in elsewhere and typed before
anything had launched the chat, the seed's message rides the create and the
user's words follow it through the send path once the agent is up. It is
sent once. It is read only by the launch of a chat whose record names no agent
yet, and that launch names one before its create starts, so no later launch,
restart, or handoff sends it again; a create that fails takes its agent back
off the record, which leaves the message for the page's "Try again" or for the
launch after a restart. It reaches the agent as the user's
first words would, the seeded conversation ahead of it, except that a slash
command goes as it is and leaves the conversation pending for the first send
after it: the words the launch itself brought, when it brought any, and
otherwise the next message, one that waited while the agent was being created
included. A chat launched as a room is not sent it: a room has no agent to act
on one.

A new workspace's first chat opens on the chat app's own words, `FIRST_RUN_WELCOME`
(the agent introducing itself, what Studio is for, and "**How do you want to start?**"). Opening it owes the
workspace's owner the provider page (`first_run.py`), and writes the chat's start suggestions
(below), "Describe what you want to make" (the recommended one), "See what others have made" and "Learn about Studio",
under the last seeded turn, with the step its first conversation stands at (the tree,
below). The turn a handover brings follows the welcome, so the suggestions sit under it. A first-run
chat with a first message is not launched for it while the provider page is owed, whatever is signed in: the
launch the owner's leaving that page makes (below) sends it, or the sign-in's when they left with nothing connected.
The message moves the chat's tree as one the user sent would, so a slash command leaves it at its
start. The shell covers the desktop with the provider page while it is owed. It hears that from the chat
root (`shell:first-run-provider-step`), and before any window of this app has loaded it asks the path the
manifest names as `first_run_provider_step_path` (`GET /api/first-run/provider-step`, which answers
`{"is_pending"}`) as it serves its own page, so the cover is up from that page's first drawing. The
provider page (`frontend/src/views/FirstRunProvidersPage.ts`) is the last page of Imbue Studio's first run, so it
stands on that run's off-white ground in Courage whatever the workspace's colour or theme (`.first-run-page` in `style.css`
sets the page's surface and text tokens to them). It offers the lanes as
tiles while nothing is connected, with Skip, and holds Next hidden in its place. Once an account is
connected the tiles give way to one row per account, marked Connected, and a last row, Add another,
whose hover says several providers can be used side by side and whose press opens the provider
chooser on its lanes under the title "Add another AI", drawn as the page's tiles so every lane fits
the dialog without a scroll on a laptop's window; Skip goes, and Next comes in a beat after the
first row (with it, under reduced motion). The first account connected there is pinned as the
workspace's default (see "Provider accounts"), and with two or more connected the page tags the
default's row "Default" and gives every other row Make default, which pins that account instead.
Every row ends in Remove, which asks first (the chat's own remove-account dialog) and then signs the
account out; with the last one removed the page shows the tiles and Skip again and holds Next. The
dialogs the page opens, that one and the provider chooser a tile or Add another opens, are white
cards in the standard look's regular ink over the
page's ground as a wash whatever theme the workspace wears (no dialog wears that ground itself), where
the chooser opened from anywhere else wears the workspace's look. The page tells the backend
when it loads (`POST /api/first-run/provider-step/shown`) and when Skip or Next ends it (`POST
/api/first-run/provider-step/done`), each with the `client_id` its URL carries (the shell's cover
names the client it frames the page in, since the cover gets no handshake); the backend passes both
on to the shell's activity log with how many accounts are connected at that moment. Leaving
the provider page with a provider connected starts the chat's agent at once, on the default account and with no
message, as any sign-in's launch does: the agent says nothing until the user picks a suggestion or
types, and that first send carries the welcome (a seed's `first_message` is the one thing this
launch sends, as above). For this chat the context block also says that
this is the user's first conversation in a new workspace and that the agent reads
`.agents/skills/first-run-onboarding/SKILL.md` before replying; the skill holds the reply to each
start suggestion word for word ("See what others have made" also has the agent open the Showcase
app, and "Learn about Studio" opens nothing), and has the agent treat anything else as an ordinary
request. The chat is marked as the
first run's by a file beside its seed, `first_run_context.txt`, of which only the presence is read.
Earlier versions started this chat's agent with a note of the
chat app's own (`<first-run-kickoff>`); the page still hides it in the transcripts that hold one.

The workspace has one **main chat**, where a text with no chat of its own goes
(`main_chat.py`). It is a pointer, like a star on one chat, kept in
`data/.apps/chat/main_chat.json`; no chat is special in itself, so a handoff, a
crash, or a relaunch leaves it where it is. The welcome chat a new workspace opens takes it first, named
"Main" (`MAIN_CHAT_NAME`), and a chat's "Make main chat" menu row (`POST
/api/chats/<chat-id>/make-main`, 409 for a helper another agent started or a recurring chat) moves it there.
A workspace that had chats before there was a main chat (one updated from an earlier
version) gets a new one instead: when the app first reads the agent list and finds chats
but no `main_chat.json`, it opens a seeded chat named "Main" on a short introduction to the
main chat (`MAIN_CHAT_INTRODUCTION`) and makes it the main chat, ahead of the chat messaged
last (often the one that ran the update) and of an older app's "Welcome" chat. It writes the
chat before `main_chat.json`, so a "Main" chat left by an opening the app was stopped in the
middle of is made the main chat on the next start rather than opened again. The seeded
welcome chat goes the other way round: it is recorded in `main_chat.json` before its own files
are written. The update's main chat is opened in the same step that makes the agent list known, which the
opener of a new workspace's welcome chat waits for, so the two never race.
When the chat it names is deleted, another takes it at once: the chat
messaged most recently, never a helper another agent started nor a recurring chat; with no chat left, the
chat the list opens (one awaiting its first send) takes it. Every `chats_updated` push
and `GET /api/chats` carry its id as `main_chat_id`. The chat list leads with it, alone
above a rule and in a medium weight, its helpers right under the rule; the root
shows it when nothing is selected, including after the chat on screen is deleted; a text
sent from the desktop launcher with Enter (the `main` launch path, a `main_chat` intake) lands in it;
and a `current_chat` intake from a window showing no chat lands in it. It can be renamed and
deleted like any chat, even before its first message: a chat that is not an agent yet takes a
rename as the name its first agent will be created with (a seeded one keeps it on its record as
`chosen_name`, so a restart keeps it) and a delete discards it, seed and all, refusing either only
while its create runs. It never sleeps: whenever a chat-list push finds its agent stopped (a stop
from elsewhere, a routine, the memory guard shedding it), the app starts it again with
`mngr start --no-resume`, trying again no sooner than a minute after a start that did not
take, and its menu offers no stop.

Every chat whose agent is running, the main chat included, has "Restart chat" in its menu (the
list's, and the header's where the list is a drawer). It is `POST /api/chats/<chat-id>/interrupt`
with `keep_queue`, so the agent's process restarts in place, whatever it was in the middle of
stops, and the messages queued for it are sent again once it is back; a chat that is working is
restarted only after the user confirms. That is how a chat picks up what agents read only as they
start, such as the workspace's cloud connections. A stopped chat keeps its own "Restart chat", which
starts it, and a room has no agent to restart.

A chat that starts with no message sends nothing and waits for the user's
first one. Fast mode is a per-chat setting with three modes
(`chat_fast_mode.py`, kept in the chat's folder as `fast_mode.json`,
`GET`/`PUT /api/chats/<chat-id>/fast-mode`):
**off** (standard speed throughout), **auto** (fast for the first
`fast_mode_turn_limit` of the user's turns, then standard speed) and **on**
(fast throughout). A new chat starts in the workspace's default mode
(`fast_mode_default` in `GET`/`PUT /api/settings`, `chat_settings.py`, stored
at `data/.apps/chat/settings.json`; off unless changed, auto's limit 2), and
a chat whose mode calls for it launches fast, a handoff's successor included:
claude through the `fast` create template, codex through a switch of the fast
axis once its agent is up and before its first message
(`is_launch_fast_switched` in `harnesses/registry.py`). The model picker's
fast row states the chat's mode and opens a submenu where the mode, auto's turn
limit and the default for new chats are set; `/fast on` and `/fast off` typed
in the composer choose the mode too. The first time auto switches a chat in a
workspace, a one-time notice over the model bar explains it.

## Suggestions

Suggestions are short entries the user can click instead of typing, above the composer and,
for a reply that has been answered, in the transcript under it
(`suggestions.py`; `specs/chat-suggestions` in the mngr repository). They are offered at two
placements: under an agent's reply (`next_step`), and on a chat with no message yet
(`new_chat`). A reply suggestion sends its label when clicked. An action suggestion carries an
`action` and never sends its label: its click does what the action names. Only the new-chat
placement offers those, and a next-step set never does.

A chat's next-step
suggestions are the replies offered under one assistant message, kept whole as one file in the
chat's folder, `data/.apps/chat/chats/<chat-id>/suggestions.json`:

```json
{
  "version": 1,
  "after_event_id": "<the event id of the assistant message these follow>",
  "source": "fixed",
  "suggestions": [
    {"suggestion_id": "start-describe", "label": "Describe what you want to make", "action": null, "is_recommended": true}
  ]
}
```

`source` is `fixed` for a set the chat app wrote itself (the first-run seed's start suggestions,
and the tree's below) and `generated` for one a model worked out. `action` is null in every
stored suggestion, and a file written without the field reads the same.

The file holds one set, the last reply's: it is replaced when a later reply's set is ready and
removed when a turn ends with none, and it is all that a restart of the app finds. So that a
reply keeps its suggestions once it has been answered, the app also remembers, in memory alone,
every set it has stored for a chat, by the reply the set follows (`suggestion_store.py`, a
`ChatSuggestionStore` the agent manager owns and every read and write of the file goes
through). A set is remembered when it is stored, by the seed or at a turn's end, and the file's
own set when the app first reads it after a start. A set stored again for the same reply
replaces the one remembered. What is remembered for a chat goes when the app stops and when the
chat is deleted, and only the newest 200 sets of a chat are kept. Nothing of it is written to
disk.

`GET /api/chats/<chat-id>/suggestions`
answers `{"status", "after_event_id", "source", "suggestions", "sets"}`: `ready` with the stored
set, `pending` while a set is being worked out (naming the reply it is for, with an empty list),
or `none` with nulls and an empty list. `sets` is every set the app remembers for the chat, the
stored one included, oldest first, each as `{"after_event_id", "source", "suggestions"}`; it is
empty for a chat with none. The route answers for a seeded chat still awaiting its first agent
as for any listed chat, and 404 for a chat the app does not know.

When a turn ends, the chat app works out replies to suggest under the agent's last message
(`suggestion_generation.py`). The agent manager reports the end once the harness has closed the
turn (for Claude, after its Stop hooks have run), and the generator settles the stored set off
that thread, one chat at a time. It asks a model only when all of these hold: next-step
suggestions are switched on; the chat is an agent chat a person talks to (not a room, and not
one an agent started); the chat is idle, with no permission request, background task, or switch
pending and nothing queued; the transcript ends on an assistant message that has text and is not
a provider failure; the stored set is not already for that message; and the chat's harness has a
`OneShotCompletion`. Whether a page is showing the chat plays no part, so a chat's suggestions
are there when its user comes back to it.

The question goes to the account the chat runs on, as chat naming's does, and never enters the
chat's transcript. It runs on a mid-sized model (the one-shot call's `medium` tier: the `sonnet`
alias for Claude, the newest "terra" model of the account's list for Codex, each falling back to
the account's default model; for Grok, the account's default model) with an allowance of 20,000
tokens for thinking (for Codex, a `medium` reasoning effort where the model offers one; Grok runs
at its model's own effort), and each model it is asked on has 120 seconds to answer. The system prompt asks for a draft,
a critique, and a shorter second list, usually two or three suggestions, each as a
`<suggestion>` element with `recommended="true"` on a clear best one; a reply whose one main
question has a few possible answers gets those answers themselves. The prompt is the end of
the conversation as tagged turns: the reply, always whole, under up to five turns before it,
cut from the oldest end to 12,000 characters. A turn is what one side said in a row, as the page
shows it: a person's own words without the context sent along with them, and the agent's text
without its tool calls or thinking.

Only the `<suggestion>` elements of the answer are read. A label is kept when it is one line of
1 to 80 characters that no earlier one repeats, up to ten, and only the first kept one may be
recommended. Before storing, the chat is read again: an answer is dropped when the reply is no
longer the chat's last word, a turn is in flight, or the switch went off meanwhile. A set that
is kept replaces the stored file; an answer with no suggestions, a failed or timed-out call, and
a turn's end at which nothing is asked all remove it, so the file never holds the set of a
reply the chat has moved past. A failed call is logged and not tried again for the same message. Each change to the
file is pushed as `suggestions_updated`, and a page showing the chat reads the route again. A
chat on a harness with no one-shot call (Pi, Antigravity, OpenCode) gets no generated sets.

A strip is one quiet line over its suggestions, which are drawn as pills in a numbered list at
the left (`views/SuggestionStrip.ts`): one pill to a row, every pill as wide as the widest, and a
label too long for the column wrapping inside its pill. A pill has a dashed outline in
`--color-neutral-8`, small corners, the tight caption's text (`type-caption-tight`, 13px on a
16px line), no shadow and a solid fill, the raised surface (`--color-surface-raised`). Its number
("1.") is drawn by the page's style, in the control face, and is no part of the pill's text. The
recommended one (at most one, and the first) is set as a success banner is: the subtle success
surface, the success text colour and a dashed success edge. A pressed pill shrinks a little,
except under reduced motion. The pills rise into place over 200 ms (`--duration-slow`), inside the
layer below, which clips them as they rise, so the rise never adds to the transcript's scroll.

The line (`suggestion-line`) is small, in the control face and the subtle text colour. At its
start is what the suggestions are called; at its far end, 2px short of where the pills end, the
word that switches the placement off ("Disable"), for the workspace's owner, while the pills are shown. That
word appears when the pointer is on the strip or the keyboard's focus is in it, and is always
there where there is no pointer to hover with.

The whole strip above the composer, line and pills, floats over the end of the transcript,
directly above the footer, which holds nothing of it: the footer's height and the composer's
place are the same with a strip shown, folded or absent. It is drawn in a layer
(`views/SuggestionLayer.ts`, `suggestion-layer`) that is the last thing in the transcript's
scroll element and sticks to its bottom edge. So the transcript keeps its full height and scrolls
underneath, the layer's own height is the room at the transcript's end that lets the last reply
be scrolled clear of the strip, and a wheel or a finger on a pill scrolls the transcript. The
layer takes no pointer events and the strip takes its own, so a click or a selection beside the
strip reaches the transcript. It is at most 60% of the scroll element's height, and a longer list
scrolls inside it, under the line. The scroll engine is told which element the layer is
(`getEndOverlayEl`, `views/transcript-scroll-engine.ts`): a reader following the end of the chat
is put at the new end in the same frame as the strip appears, so the reply ends just above it
with nothing of it underneath; a reader who is at the end without following (they pressed on the
transcript there) is carried along too; a reader who has scrolled up sees nothing move; and a
press on a pill does not count as one on the transcript.

The strip sits at the left of the transcript's column, and its pills' words start where the
composer's own text does: the layer measures both and moves the strip by the difference
(`views/suggestion-alignment.ts`), again whenever the layer, the composer's text box or the strip
changes size and once the page's fonts have loaded. What scrolls behind the strip shows through a
veil the size of the strip alone: the page's surface at 55%, over a 10px blur, fading out at its
top and sides (`style.css`, `suggestion-layer`).

A chat's transcript ends with no padding of its own. What it ends on (the last reply's "Done"
mark, a person's bubble, the status row) brings a 20px margin, and a strip's line stands 16px
under that, which is the room its veil fades out in.

The first-run welcome is carried in by the agent's character, once, in the welcome chat, the one a
first-run workspace opened on (`models/FirstRunWelcome.ts`, `views/first-run-welcome.ts`,
`views/WelcomeCharacter.ts`): the onboarding prototype's workspace entrance played inside the chat.
It plays once the first run's provider page is off the chat (`isFirstRunProviderPageUp`,
`models/Providers.ts`: while the step is owed and, under a chrome that washes the page's exit, for
the cover time the shell keeps the page up after it, `FIRST_RUN_EXIT_COVER_MS`; the provider
page's frame hears of the wash and leaves it in session storage for the chat pages under it, which
take the step as ended when that frame says the owner left the page, as the shell does, rather than
when their own next read of the accounts, which can come back well after, says so), and
somebody can be looking at the chat (`isChatOnScreen`, `shell.ts`: shown by the shell and laid
out, and for a page visited directly in a visible document). The character appears 160px across in
the middle of what the chat shows, jumps, and is carried over an arc into the face beside the
welcome's first message; each message then fades in whole as the character lands beside it, the
next one gliding it down a beat after the last could be read, and the agent's name comes in on its
first landing. A beat after the last message it leaves. In a desktop shell whose avatar floats over
the windows as the agent's character, the page asks the shell to fly it there (`askAvatarFlight`,
`shell.ts`: `shell:avatar-flight` with the box it draws the character's body in), and on a yes stops
drawing its own at once while the shell draws one in the same spot and flies it into the avatar;
the chat's own picture beside the first message fades in as it lands. Otherwise (no shell, a no, or
no answer within a second) it slides straight back up to the face beside the first, easing in and
out, where the chat's own picture fades in as it fades out. Either way the welcome is left drawn
exactly as a later page draws it. From the first time the chat is drawn on screen with its welcome
still to play (before the transcript has loaded, and while the welcome waits for the provider page)
until the shell takes its character to fly or the welcome is over, the page holds the floating
avatar out of sight (`shell:avatar-hold`), and a flight keeps it out of sight until the character
lands as it, so the avatar is never seen in its corner before the character flies into it. The
character is the shared library's (`@imbue/workspace-ui/src/character/`), in the desktop character's
colour (`--desk-avatar-color`, which the standard theme sets in the shell alone, to the workspace
colour's primary, so a chat page falls back to `--color-surface-primary-bold`), drawn in the box the
stretch's picture sits in, so it scrolls with the transcript and moves nothing in it: the welcome's
messages keep their places unseen until they come in, and its name, picture and line are held back
the same way. The page knows that it shows the welcome chat, with nothing yet answered to its
welcome, from its own document (`isWelcomeUnanswered`, `document-meta.ts`, which the chat app writes
from the chat's first-run mark and tree), so the welcome is held from the first draw of its
transcript, whether or not the chat list has reached the page, and a browser that never saw the
welcome holds nothing in a chat whose welcome was answered elsewhere. A welcome still waiting to
play is drawn unseen as well until the page has read its accounts and while the chat is off screen.
Past that it is drawn whole while it waits on the provider page, which covers the owner's chat and
nobody else's (a viewer who is not the owner, a preview and a visit to the chat's own address read
the welcome meanwhile), and what it holds back goes at once, without a fade, as it starts to play.
The chat's start suggestions wait behind the welcome (`isWelcomeComingIn`, which `chatStrips`
reads): from the draw that finds the welcome chat with nobody having spoken in it until the welcome
is over and the character gone, about eight seconds in (nine when it flies into the avatar),
nothing floats over the transcript, neither a strip's line nor its pills, and no answered reply's
line is drawn under the welcome, nor the one saying when its last message was; then the set rises in
as any set does. The welcome is marked played in the page's `localStorage` as it starts, so a reload
in the middle of it, or any later visit, shows it as it ends, and so does another page of the
browser that was still waiting to play it, which reads the mark on each draw until it plays; reduced
motion skips it, and a message sent while it plays ends it at once.

Next-step suggestions are a strip directly above the composer
(`views/NextStepSuggestions.ts`). It floats over the transcript, so a set that arrives moves
nothing in the footer, and there is none while a reply is under way, while no set is ready, in a
room, and once next-step suggestions are switched off. The page takes a set up there only when
the answer's
`after_event_id` is the id of the last assistant message the page holds, no user message follows
that message, the page holds the transcript's end, and the chat's turn is done; so a set left
from an earlier turn never shows above the composer. A chat nobody has spoken in has no turn to
be in and counts as done: a seeded chat awaiting its first agent, and one whose first agent is
starting with nothing sent to it (no message brought by its launch, held for it, or on its way
from the page), which is how a first-run chat's start suggestions stay shown while the agent the
provider page started comes up. A generated set arrives a few seconds after its reply, with the
push. Once a set is taken up, the strip's line is a button with a chevron: folded, it says
"Suggestions (N)", and a click shows the pills under the line and turns the words into "Hide",
which folds them away again; while they are shown the line carries "Disable" at its far end, for
the workspace's owner. Each names itself in full ("Hide suggestions", "Disable suggestions") to
screen readers.
A fixed set
starts shown, so the first conversation's choices are never behind a click, and a generated set
starts hidden. Every suggestion of a shown set is drawn.

Clicking a suggestion sends its label
through the composer, so the transcript shows exactly what the pill said: the label alone with
an empty draft, else the draft's text, a newline, and the label, with the draft's attachments;
it queues behind a running turn, launches a chat awaiting its first message, and carries out an
armed switch, as a typed message does. With no provider signed in, or the chat's account signed
out, the click opens the provider chooser and sends nothing, and the suggestions stay for a
second click; while a switch is being prepared it does nothing. A click while dictating ends the
dictation as a press of Send does, and the label goes out after the words heard so far, on a line
of its own.

The suggestions belong to the reply they were made for. When a message is sent, by a suggestion
or by typing, or a turn starts from anywhere else, the set leaves the composer at once and is
drawn in the transcript under the assistant message it follows
(`views/AnsweredReplySuggestions.ts`): the same line, "Suggestions (N)", always folded to
begin with, starting where the reply's own text does, whose click shows the pills under it and
turns it into "Hide". A pill
clicked there is sent now, through the composer like any other, and the line stays. The
suggestion the reply was answered with is checked off there instead: a check stands where its
number would, and the pill is dimmed and disabled. The page reads which one that is from the
transcript (`answerToReply`, `views/last-reply.ts`; `pickedSuggestion`,
`views/SuggestionStrip.ts`): the suggestion whose label is the first message a person sent
after the reply, or that message's last line, since a pill clicked over a draft is sent under
the draft's words. So a reloaded page checks off the same one, and a reply answered in the
person's own words has none checked. The line offers
no way to switch the placement off. Every answered reply the page knows a set for keeps its
line: the page keeps each set it is sent by the reply it follows (`sets`, and the stored set it
drew above the composer, so the line is there the moment the message is sent), and draws one
under its reply unless that reply is the one the chat now waits on, whose set belongs above the
composer. The welcome chat draws none while its welcome comes in (`isWelcomeComingIn`, read in
`views/ChatPanel.ts`): no reply there has been answered, and a page the chat list has not
reached cannot yet tell that the chat waits on its last one. Whether a line's pills are shown is the page's own memory, gone
with a reload. Since the chat app remembers the sets in memory alone, a restart of the app
leaves a newly loaded page with the line of the last reply only. The line is a part of its own
in the reply's stretch of the transcript, after the message (`views/conversation-rows.ts`), not
inside the message, which is drawn once and kept. A room shows neither the strip above the
composer nor any line in its transcript, and nor does a chat while next-step suggestions are switched
off.

A first-run chat's first conversation is a small tree (`first_run_tree.py`), and the
suggestions under its scripted replies are the chat app's own. The chat's folder holds the step
the conversation stands at, `first_run_tree.json` (`{"version": 1, "step": "start"}`), written
with the seed and moved by each message the chat takes from its user, whether delivered to its
agent or held for one still being created; a send the chat refuses and a slash command move
nothing:

| From | Message | To |
|---|---|---|
| `start` | anything | `done` |
| `categories` | anything | `connectors` |
| `connectors` | anything | `ideas` |
| `ideas` | "More ideas" | `ideas` |
| `ideas` | anything else | `done` |

Every answer to the welcome ends the tree. The `categories`, `connectors` and `ideas` steps are the
ideas flow an older welcome's "Get ideas for what to make" began, and only a conversation an older
build left in that flow reaches them; the skill scripts none of their replies. The message is
compared trimmed, so a click and the same words typed are one thing. A first-run
chat with no step file (one seeded before the tree was recorded) is at `start` until its first
agent joins it and `done` afterwards. While the step is not `done`, a turn's end stores the
tree's set under the reply with no model asked, as `source: fixed`: none at `categories` (the
reply asks what the workspace is for), "Show me some ideas" at `connectors` (it asks which apps
the user has), and at `ideas` one suggestion per idea the reply lists, then "More ideas" and
"Something else". An idea's name is the bold text that opens a list item (`- **<name>**: ...`),
the form an older version of the skill had the agent write; up to ten are read, each one line of at most 80
characters, in order and without repeats. A fixed set needs neither the switch (the page hides
it while the switch is off) nor a harness with a one-shot call, but like any set it is stored
only under a reply the agent wrote, in a chat that is idle with nothing queued. A reply at
`ideas` that lists no idea in that form is left to a model: the generator runs with a "Fixed
onboarding suggestions" section added to its system prompt, and the set is stored as
`generated`. A reply at `start` (the answer to a slash command, which moves nothing) and every
reply once the step is `done` get suggestions as in any other chat.

The tree's two questions come with pickers. An assistant message that carries
`<studio_category_picker/>` or `<studio_connector_picker/>` on a line of its own, outside a code
fence, is drawn with the picker in the tag's place (`studio-widgets.ts`, `views/StudioPickers.ts`):
three columns of category pills (Work, Life, Creative), or a wrapping row of fifteen apps, each
with its bundled service mark (`views/service-marks.ts`) or its name alone when no mark is
bundled for it. A click on a pill adds its label and a comma to the composer's draft, or takes
them out again (`models/ComposerDraft.ts`), and the pill reads as pressed while the draft holds
them, so a picker has no state of its own and the user sends the draft themselves, with anything
of their own typed in. Each picker ends in an "Other" pill (the category picker's at the end of
its Creative column) that says so: it works as every pill does, but what it puts in the draft is
a prompt to write over in place of its label, "Write whatever you want!" from the category picker
and "Write whatever data you want here!" from the connector picker. It is no category and no
app. A picker takes clicks only in the reply the chat waits on its user to
answer (its last assistant message, with nothing said since and its turn done); in an earlier
message it is drawn disabled. The first category picked in a workspace points a coach mark
(`@imbue/workspace-ui`'s `components/CoachMark.ts`) at the composer's send button, "Click this
button to send your message", recorded as `is_picker_send_hint_shown` in the chat settings so it
shows once; it goes on "Got it", on a click of the button, and when a message is sent any other
way.

New-chat suggestions are things worth trying in Studio that this workspace's owner has not done
yet, offered on a chat nobody has spoken in (`new_chat_suggestions.py`). They are the
workspace's onboarding items, whose order, labels and rule for when one is done are kept in
`system/libs/onboarding_activity` (`items.py`), but for the first, "Take a quick tour", which
the onboarding checklist and the launcher offer instead. Each is an action suggestion, offered
until its item is done:

| Id | Label | Action | Done when |
|---|---|---|---|
| `build_app` | Build an app | `build_app_request` | the registry holds an app the user built |
| `connect_data` | Connect your data | `connect_data_request` | `permission_request_filed` is set |
| `phone_access` | Access Studio on mobile | `phone_access` | `phone_layout_used` is set |
| `new_chat` | Work in parallel | `new_chat_coach` | `second_chat_started` is set |

`build_app` is also held back while a build may be under way, which is while
`app_build_started` was last set within the past hour. The onboarding checklist app
(`system/apps/onboarding_checklist`) shows the same items, the tour first, from the same
library. A click on its `new_chat` entry reaches the same coach mark from outside the chat: the
checklist sends `onboarding:show-new-chat-pointer` through the shell, which posts it to
`POST /api/show-new-chat-pointer` (`new_chat_pointer.py`), and the chat app has the shell bring
the chat root forward at `/?open=new-chat-pointer`, which the root reads as an ask to draw the
mark at its New chat button and drops from the path it reports, keeping the chat it shows.

The names in the last column are onboarding markers: empty files under
`data/.state/onboarding_activity/` that are only ever set, so a fact stays true after what
proved it is gone (a deleted chat, a phone put away). The chat app sets two of them
(`onboarding_markers.py`):

- `second_chat_started`, when a person starts an agent chat while another chat a person talks
  to exists. A person starts one through `POST /api/chats/create`, or through an intake
  (`POST /api/chats/intake`, the shell launcher's "New Chat" and a window's "Chat about this
  app") that makes a chat rather than finds one, whether the chat is created at once or minted
  to await its first send. Either request counts as a person's when it names the client it came
  from in `client_id`, as the page's own create and the shell's intake do and a script's
  (`message_chat.py --create`) does not. An intake that sends or drafts into a chat that exists
  makes none, and a room is never one. A chat a person talks to is a listed agent chat that no
  agent started, or one not on an agent yet, a seeded chat awaiting its first message included.
  The chat being made never counts as the other one, so the first message that launches the
  chat a workspace opened on starts no second chat.
- `permission_request_filed`, when the agent manager reads a tool result that files a permission
  request, in any chat it follows, whether or not the request has been settled since. It is
  written once per run of the app, so a transcript read again does not write it again. A request
  filed in a chat the app follows no transcript of is not seen.

The shell sets `tour_finished` and `phone_layout_used`, and the build-app skill's scaffolder sets
`app_build_started` on every run. An app the user built is what `app_manifest.has_user_built_app`
says it is: a registry row that is neither `system` nor `internal`, registered by a package the
root `pyproject.toml` does not list as its own or by a directory an app record says this workspace
built (a wrapped server, which has no package), which leaves out the template's apps, a new
app's mock frame, and a preview.

`GET /api/suggestions/new-chat?chat_id=<chat-id>` answers `{"suggestions": [...]}`: every
suggestion that is offered, in the table's order, each as
`{"suggestion_id", "label", "action", "is_recommended": false}`. The list is empty when none is
offered here at all, which is when any of these holds: the requester is not the workspace's
owner (`X-Imbue-Identity`; a request with no header is the owner's); new-chat suggestions are
switched off; the workspace's first conversation is still following its tree
(`AgentManager.get_first_conversation_state`, below) and the tour has not finished
(`tour_finished` is not set, or cannot be read); or `chat_id` names the first-run chat while
its tree's step is not `done`. So the owner is offered them once the tour has finished or the
first conversation has left its tree, whichever comes first. From the first conversation's end
the shell may put the onboarding checklist up (once a reply has run for 15 seconds without a
break), which offers the same things to try; an owner whose tour finished while the first-run
chat sat unanswered is offered them in every other chat. `chat_id` may be left out or name a chat the app does not know yet: such a chat has no
tree of its own, and is held back only as every chat is. The route answers every suggestion
that is offered and leaves it to the page to drop the ones it cannot carry out and to decide
how many to draw.

The page draws them as one strip (`frontend/src/models/NewChatSuggestions.ts`,
`views/NewChatStrip.ts`), named "Things to try". It is there on a chat
nobody has said anything in, as soon as the chat is on screen, with what the route answers. On
the chat's first message, one of this page's still on its way included, the strip goes for
good, and nothing is left to open it by. The first-run chat never shows it: the route answers
that chat nothing while its tree is in progress, and its first strip is the tree's. The strip
shows the first three suggestions the page can act on and is absent when there are none. The
page keeps only a suggestion whose action it knows, so a newer backend never produces a dead
pill.

The strips of the two placements read alike: one quiet line (`suggestion-line`) over the pills
(`suggestion-strip-pills`), in a column at the composer's width in the layer over the
transcript's end (`views/ChatSuggestions.ts`). The new-chat strip's pills are always shown, so
its line is its name as plain words, "Things to try", with "Disable" at its far end, and the
strip's going moves nothing in the footer. The two strips are
never drawn together: a chat nobody has spoken in has no reply to suggest answers to, and the
first-run chat is offered no new-chat suggestions. Should both ever be there, the next-step
strip is the one drawn.

A click on a new-chat suggestion records nothing. `build_app_request` and
`connect_data_request` send the chat's agent a request for help, as a picked suggestion is sent.
The others point the user at a control, every time they are clicked, and the layer that owns the
control draws the bubble (`views/suggestion-actions.ts`); every bubble has one button, "Got it".
The words of both requests are the shared library's
(`system/libs/workspace_ui/src/onboarding_pointers.ts`), which the onboarding checklist uses too:

| Action | Who draws | What the page does |
|---|---|---|
| `new_chat_coach` | the chat list | calls `showNewChatCoachMark()` on the chat root that frames it (`window.parent.chatRootEmbed`); the root points a coach mark at its New chat button, which pulses, and in the phone layout opens the list's drawer first (`root/newChatCoachMark.ts`) |
| `build_app_request` | the chat page | sends the chat's agent "Can you help me build an app?", which it answers with a scripted reply (below) |
| `connect_data_request` | the chat page | sends the chat's agent "Can you help me connect my data?", as the composer's "+" menu does |
| `phone_access` | the Imbue Studio app | posts `minds:open-share-settings {coachMark: "mobile-access"}`, naming no app; the Imbue Studio app opens its share panel on the workspace with a bubble at its phone-access control |

Before it takes the first three, the page drops the suggestions whose click needs a layer it
cannot reach: `new_chat` in a chat page no chat list frames, and `phone_access` unless the
shell's handshake says `showsCoachMarks`, which is what an Imbue Studio app that draws coach
marks announces (the chat root keeps the handshake it hands its
pages up to date when the app speaks after the shell did).

The chat app answers "Can you help me build an app?" with the reply a new workspace's first
conversation gives "Describe what you want to make" (path A of the `first-run-onboarding`
skill), whether this suggestion sent it, the onboarding checklist's "Build an app" entry did
(through the shell's `shell:start-with-text`, to the main chat), or the user typed it. When it
hands an agent those exact words, surrounding spaces aside, it puts a constant
`<build-app-request>` block in front of them (`build_app_request.py`, after a visitor's
`[from: <name>]` prefix) that asks for that reply word for word and nothing else; a room's
messages never get one. The page takes off exactly that block and shows the words alone
(`prompt_with_context` in `harnesses/message_display.py`), so other text between the same tags
shows as written. Text handed back to a composer (what Stop takes back, the queue a switch
drains, a cancelled switch's confirming message, a shoulder tap's failed resend) has the block
taken off too. A message with anything more in it, an attached file included, is an ordinary
message.

Every create a person presses a button for names the browser it came from (`client_id`, the
per-browser id a send carries too): the New chat button's, the one "Start a new chat" makes in
the switch dialog and the failed-switch notice, and the launch of a chat that was waiting for
its first send. That is what lets the chat app count each as a chat a person started; a
script's create names none.

A marker or a registry that cannot be read counts against the suggestions that read it, so
nothing is offered rather than everything: an unreadable marker directory offers nothing.
A marker that cannot be written is logged, and the request or the transcript read that noticed
the fact goes on as it would have; the suggestion it would have retired may then be offered
again.

Two workspace-wide switches say which suggestions are offered, each on unless changed:
`is_next_step_suggestions_enabled` and `is_new_chat_suggestions_enabled` in the chat settings
(`chat_settings.py`, `GET /api/settings`). The next-step switch governs the strip above the
composer and the lines in the transcript, and the new-chat switch what
`GET /api/suggestions/new-chat` answers. `PUT /api/settings` replaces the settings whole, so a
writer that knows fewer fields would reset the rest; `PUT /api/settings/suggestions` takes
either switch or both, changes only those (one left out or null stays as it is), and answers
the settings as `GET /api/settings` does. `GET /api/settings/suggestions` reads them at the same
path, which the manifest names as `suggestion_settings_path`: the shell's workspace routes
(`GET` and `PUT /api/workspace/suggestions`) pass a client's read and write there. The settings file and both `PUT` routes drop a field the
settings do not hold, so a file or a writer that carries one keeps every other value. Each
placement's strip shows the workspace's owner its own link on its line while its pills are shown
("Disable", named "Disable suggestions" on the next-step line and "Disable new chat suggestions"
on the new-chat strip's), which switches that placement off through that route: the strip goes, a
notice with "Undo" takes its place for a few seconds, and where the Imbue Studio app says it
opens workspace settings the link opens them on their Suggestions group, whose switches write
through the same route. Every write through either settings route is pushed to every page as
`settings_updated` on `/api/ws`, and each page reads the settings again, so a strip switched off
on one page goes at once on all of them.

## Telling the shell a reply is under way

A chat page tells the shell whether a reply is under way in the chat it shows
(`frontend/src/views/AgentWorkingReport.ts`, which the chat panel draws in every chat, whatever
suggestions are drawn or switched off): `shell:agent-working {isWorking}` when a reply starts
or stops being under way in its chat (never for a room, nor for a first agent starting with
nothing sent to it), again when a shell greets it while one is, and `false` when the page stops
showing the chat. While the page cannot tell, the chat or its transcript not having arrived,
it says nothing new. A chat whose agent is stopped, or whose create or switch to another agent
failed, has no reply on its way, so no turn is under way in it until a message is sent. The
shell hears every page the chat root frames as the root, so the root does not pass the message
on: it keeps each page's last word (`frontend/src/root/pageReports.ts`) and tells the
shell `isWorking: true` while any page it holds says so and `false` once none does, when that
changes and again when the shell greets the root while one does. A page whose frame is
evicted, removed, or loads again takes its word with it, so a chat that finishes while another
still works does not read as stopped, and one deleted mid-turn leaves nothing behind. The
shell counts the message as the agent's work, since the avatar's status is prompt only for a
harness that reports its activity to mngr: on it the shell begins its show-around tour when
one is due, and otherwise puts the onboarding checklist up once an agent has worked
for 15 seconds without a break.

## Telling the shell the first conversation is under way

The shell shows nothing by itself on the agent's work (neither the onboarding checklist nor
its tour) while a new workspace's first conversation is still following its tree
(`first_run_tree.py`), so nothing comes up on top of the scripted first replies. The chat app
holds the fact (`AgentManager.get_first_conversation_state`): pending exactly while a chat it
lists is a first-run chat whose step is not `done`, by the same reading of the step as
everywhere else (a chat with no step file is at `start` until its first agent joins it). A
workspace with no first-run chat, or one whose first-run chat was deleted, has none. Every
`chats_updated` push carries it as `is_first_conversation_pending`, so a page learns it as it
connects, and the message that moves the tree to `done` pushes the chat list at once rather
than leaving the news to the next change of a chat.

The tree file also records whether the message that ended it asked for the shell's tour
(`FirstRunTree.is_tour_asked`), and every `chats_updated` push carries that as
`is_tour_asked_by_first_conversation`, read with the same call: true while a chat the app lists
is a first-run chat whose tree says so. No pick of today's welcome asks for it; only a tree an
older build ended on its welcome's "See what Studio can do" says so.

The chat root passes both to the shell (`frontend/src/root/firstConversationReport.ts`) as
`shell:first-conversation-step {isPending, isTourAsked}`: once its first chat list has
arrived, each time either changes, and again when a shell greets it. The root sends it, not a
chat page, since the root is loaded whichever chat is on screen. The shell keeps the root's
word until its frame loads again or goes, and acts as the conversation ends when a reply is
already under way, else with the next reply: it runs its show-around tour when the
conversation asked for it, and otherwise puts the onboarding checklist up once that reply has
run for 15 seconds without a break. A shell brings up neither until a root has spoken, so one
that loads while an agent works does not take a conversation its root has yet to speak of for
one that is over; a shell that frames no chat root (its chat window not shown since the shell's
page loaded) hears nothing, and stops waiting after 10 seconds. Every first message ends the
tree, so the checklist comes 15 seconds into the work on its reply, or, for a reply done sooner,
with the first later stretch of work that lasts that long; a conversation an older build left in
the ideas flow waits until an idea is picked, or anything but "More ideas" is said, at the list
of ideas.

## Chat names

A new chat is minted as "Chat N". Its first message is sent, in the background
and outside the chat, to the cheapest model the chat's account offers
(`chat_naming.py`, through the harness's `OneShotCompletion`, from an empty
directory with no session kept, given 60 seconds to answer), and the answer, a
short title such as "Simple map app", renames the chat the way the rail's
rename does. Models are named
by family rather than by id, so a change to a provider's model list moves the
call to the new model instead of breaking it:

- Claude: `claude -p` with no tools, no MCP servers and thinking off, on the
  `haiku` alias; the account's default model when it refuses that.
- Codex: `codex exec` with every tool that acts off, the system prompt as its
  instructions and the account's config ignored, on the newest "luna" model in
  the account's own model list (the sidecar a model probe keeps in the account
  folder, probed once when there is none) at its lowest reasoning effort; the
  account's default model when it offers no luna, or refuses it.
- Grok: `grok -p` with no tools, for one turn, on the account's default model
  (the one its chats start on), from a grok home that holds a copy of the
  account's `config.toml` and is removed with the call.

The message goes to the model inside `<message>` tags, with the instruction
repeated after it, and the system prompt says it is text to title: a small model
handed a bare "what's 2+2?" answers "4" rather than naming the chat. The title
names the message's one main subject as tersely as it can while still saying
what the chat is about, in fewer than 40 characters and preferably far fewer,
and leaves out the details a long message lists (the tools, sources, places or
steps it names). A leading label ("Title: ") is
dropped from the answer, and an answer with a colon is refused: a "Short name:
description" title's two halves restate each other ("Map app: build a simple map
application"). A title longer than 40 characters is cut at a word and ends in
"..." ("Information flow diagram for Obsidian..."), and the cut is logged as a
warning.

Names are ASCII. A chat's true name is the ASCII part of its name, so a name in
another script would leave it a fragment ("React 待办应用" -> "React") or nothing,
and the rename would be refused. The model is asked to title a message in a
Latin-alphabet language in that language without accents, and any other message
in English; the parser drops whatever accents remain, spells typographic quotes
and dashes in ASCII ("é" -> "e", "’" -> "'"), and refuses the rest.

The question goes out alongside the send, not after it: the account is known
from the moment a create starts (`resolve_chat_account_binding`), so a chat
still coming up is asked about too. The answer is shown in the chat list as soon
as it arrives (`show_automatic_title`), ahead of the slower `mngr rename` that
makes it the chat's own name; a rename that does not land takes the shown name
back. The name is set once and does not follow the chat as its topic drifts. An
opening with no clear subject ("hi") leaves "Chat N" and the next message is
tried, up to three messages. A title another chat already has gets the first
free number after it ("Simple map app 2"), up to 9. Only a chat still wearing a
name nobody chose is renamed: exactly "Chat N", or a seed title other than
"Main" (an older Mind app's "Welcome"), named from the first message the
user sends in it. A
name the user or an agent chose is left alone. What has been tried is kept in
`naming.json` in the chat's folder, so a restart neither renames a named chat
nor retries past the limit. A harness with no `OneShotCompletion` (Pi,
Antigravity, OpenCode) keeps the minted name, and a secondary chat
names nothing.

A name a person or an agent gives wins over the automatic one. While their
rename runs, the chat no longer counts as wearing a placeholder name, so no
automatic name is shown or made for it; and renames of one chat run one at a
time (`_rename_lock_for`), so an automatic rename that started first finishes
before theirs, which lands last. The observe stream can deliver a snapshot it
read before a rename after the rename returned; the manager keeps the new name
over such a snapshot (`_RecentRename`) until the stream reports the rename, so
the list never flips back to the old name. The rail shows a typed name at once
(`root/pendingRenames.ts`) and keeps it until the chat app answers: an automatic
name shown meanwhile does not replace it, and a refusal brings the old name back.
A name another chat already has never gets a dialog: the list checks the names
it shows before sending (case aside), and keeps the field open with a red line
under it ("A chat named "X" already exists. Pick another name."); Escape, or
leaving the field, puts the old name back. The chat app's own rule is wider (it
also counts names that differ only in punctuation), so its 409 for a taken name
carries `kind: "name_taken"` and the list reopens the field with the same line.
Any other refused rename or delete says why in the chat root's notice
(`root/rootNotice.ts`, a dialog over the list): a fixed line saying what did not
happen with the chat app's reason under it, or that whether it happened is not
known when nothing answered, plus Rename again or Try again. A notice that comes
while a chat's name is being typed waits until that field closes, since the
dialog would take its focus and save the half-typed name.

## Compaction

Compaction replaces a chat's conversation context with a summary the agent
carries on from. The chat app compacts idle chats on its own, shows a compaction
while it runs, and shows each one in the transcript as two chips that say why it
happened.

**Idle compaction.** A provider caches the prompt a chat sends, so a message sent
while the cache is warm pays a fraction of the price for the context it repeats.
The cache expires after a fixed idle time (60 minutes for Claude, 30 for Codex,
and for Pi 30 on an OpenAI model and 60 otherwise), and the next message pays to
cache the whole context again. Idle compaction compacts a long chat just before
that happens, while reading its context is still cheap, so the next message
caches a short summary instead; the Auto-compact submenu sums it up as "Saves
~50% by compacting right before the cache expires." The chat app's sweep
(`autocompact.py`) runs every 60 seconds and hands the running chats that have
Auto-compact on to mngr's autocompact plugin, in process
(`compact_stale_agents_by_name`). The plugin compacts a chat that has been idle
for its cache TTL minus 3 minutes and holds more than 200,000 context tokens,
once per idle period: a compacted chat is not compacted again until it finishes
another turn. Workers (`agent_created=true`) and the primary agent are never
passed to it, a secondary chat app runs no sweep, and with no chat opted in the
sweep does no work at all. The plugin's rules are in its README in the mngr repo
(`libs/mngr_autocompact/README.md`); the cron-driven `mngr autocompact run` it
describes is not used here, since the sweep is the timer.

Idle compaction applies to the harnesses mngr can compact: Claude, Codex and Pi
(`supports_compaction` in `harnesses/registry.py`, shipped on `/api/harnesses`).
Antigravity, OpenCode and Grok chats are never compacted or passed to the plugin,
and their model menu has no Auto-compact row.

**The Auto-compact setting.** Each chat is On or Off, chosen in the model menu's
Auto-compact submenu, which ends with a "New chats start with" row whose On /
Off segments show and set the workspace default, independent of the chat's own
choice. The setting is kept in the chat's folder as `autocompact.json`
(`chat_autocompact.py`,
`GET`/`PUT /api/chats/<chat-id>/autocompact` with `{"is_enabled": true}`). A
new chat copies the workspace default (`autocompact_default` in
`GET`/`PUT /api/settings`, stored at `data/.apps/chat/settings.json`; on unless
changed) into that file at its first launch, so a later change of the default
leaves existing chats alone, and the setting travels across handoffs and
rebinds as fast mode does. A chat created before the setting existed has no
file and follows the default until its toggle is changed. The chat's agent
carries the setting as the label `autocompact=on|off`, stamped at create and
handoff and rewritten by `mngr label` when the toggle changes (a stopped agent
included), so `mngr list` shows it. The label is for display: the sweep reads
the file, and a create request may not set the label.

The setting controls idle compaction only. A chat with Auto-compact off is still
compacted when its harness reaches its own context limit (Claude's
auto-compaction, for one) and when the user types `/compact`. What a composer
`/compact` does is the harness's `composer_compact_handling` in
`harnesses/registry.py`. In a Claude chat it reaches Claude as its own command.
In a Codex or Pi chat it is never sent, since either would hand it to the model
as prose: the chat app asks mngr to compact the agent instead, through the same
`request_compaction` call the sweep makes (`MngrMessenger.request_compaction`),
passing any text after `/compact` as instructions (Pi uses them, Codex ignores
them). mngr records the compaction against the agent's idle period, so the sweep
does not compact it again before its next turn. The send answers 200 with
`status: compaction_requested`, and the composer drops its "Sending…" bubble
then, since no transcript turn will replace it; the status and chips below show
the compaction. Such a `/compact` is declined with the "/compact wasn't sent"
notice, asking nothing of mngr, when nothing was said since the last compaction
(`kind: nothing_to_compact`), and while the agent is mid-turn, compacting, has
messages queued, or is stopped (`kind: compact_unavailable`), since both
harnesses start a compaction in place of a running turn; mngr re-checks the idle
period under the agent's message lock and declines the same way. A request mngr
fails is a send failure in mngr's words. pi refuses a compaction of a session
too small to cut without telling anyone but stderr, so such a Pi `/compact`
leaves the status up until the chat's next turn or the 10-minute timeout. In a
Claude chat the typed `/compact` shows
as the user's own bubble: Claude Code records it as it is submitted, and records
it again, as the command's expansion, once the compaction ends; the session
parser emits the first as an ordinary user message and the second hidden, both
marked `non_turn_tail`. The first one's arrival is what retires the composer's
"Sending…" bubble for it, so a message queued behind the compaction shows once.
The idle sweep's `/compact` is recorded the same way, but the user never typed
it, so it shows on its compaction's start chip (below) instead of as a bubble.

**The "Compacting…" status.** While a chat's context is being compacted its
activity state is `COMPACTING` (`compaction_status.py`, applied in
`agent_manager.py`). Claude's marker (below) wins over a turn in progress,
since Claude's own compaction runs mid-turn; a compaction the chat asked for
shows only once the agent is idle, so a `/compact` queued behind a running turn
leaves the turn's label up until the turn ends. The exception is Codex, which
runs its compaction as a turn (`is_compaction_run_as_turn` on its activity
tracker): the chat asks it to compact only while idle, so its request shows
over that turn. Pi writes no marker and compacts outside any turn, so a user
turn that starts after the chat's request ends the request: pi runs no turn
while it compacts, so its compaction is over or it refused it. A stopped agent
still reads idle. It counts as working: the chat list shows the chat as working, and the
composer stays open, with a message sent meanwhile queued behind the
compaction. The status row at the end of the transcript names who started it, from
the snapshot's `active_agent.compaction_cause` (set only while the state is
`COMPACTING`; the cause rules are under "Why a chat was compacted"): "Compacting
as requested…" (`manual`), "Compacting while idle…" (`idle`), "Compacting to
free up context…" (`native`), or "Compacting…" when the cause is unknown. Once a
message is queued, ", then replying…" takes the place of the ellipsis
("Compacting while idle, then replying…"). The transcript shows the compaction's
start chip (below) where its chips will land, named as the strip names it
without the queued suffix, until the "Context was compacted" event arrives and
the pair replaces it. The state comes from two signals:

- mngr's Claude hooks: `PreCompact` writes a `compacting` marker in the agent's
  state dir, and `PostCompact` removes it and writes `last_compaction.json`. The
  chat app polls the marker every second. This covers every compaction of a
  Claude chat: the sweep's, a `/compact` typed in the composer or the terminal,
  and Claude's own. mngr writes these hooks when it creates an agent, and an
  update that moves mngr writes them into an older Claude agent that is stopped
  when the update lands or that the update restarts (`update-self`); until then
  an older agent lacks them (a handoff's successor is a new agent; a rebind
  keeps the old one).
- The chat app's own requests: the sweep's and a composer `/compact`'s, on every
  harness mngr can compact.

So the status does not show for a Codex or Pi chat's own compaction, or for an
older Claude agent's own compaction or a `/compact` typed in its terminal until
that upgrade has reached it. It
clears when the compaction finishes: the "Context was compacted" event arrives,
or for Claude the marker goes or `last_compaction.json` records a finish after
the request, or for Pi a user turn starts after it. One that never reports completion (cancelled, failed, or crashed)
stops showing after 10 minutes (`PENDING_COMPACTION_TIMEOUT_SECONDS`), and a
marker older than that is ignored. A request on a chat nobody has open, which no
"Context was compacted" event can end, stops after 3 minutes instead
(`UNWATCHED_PENDING_COMPACTION_TIMEOUT_SECONDS`) unless Claude's
`last_compaction.json` ends it first. In a Claude chat the stop button stays up
during a compaction: with no turn in flight it presses Claude's cancel chord
(`M-q`, bound to `chat:cancel`, the action Escape takes), which cancels the
compaction. When a chord or a restart was actually sent, the app drops the
marker and its own pending request, since a cancelled compaction reports no
completion; a stop that found nothing to interrupt leaves them alone. Codex and Pi interrupts do not
cancel a compaction (`can_interrupt_compaction`), so their stop button is hidden
while they compact. A `/compact` typed in a Claude chat's composer before the
agent's first reply is declined with "Nothing to compact yet." (a 409 with
`kind: nothing_to_compact`, which the composer shows as a declined-command
notice, keeping the typed text) and never reaches Claude, which would refuse it
only after its `PreCompact` hook had written the marker; a `/compact` Claude
Code refuses for any other reason leaves the status up until the 10-minute
timeout or the stop button clears it.

**The compaction chips.** Each "Context was compacted" event shows as two chips
in the same chip rows the agent's tool calls use (`compaction-chips.ts`): one for
the start (lucide `package-open`), named as the status row names the running
compaction, and one for the finish (lucide `package`), reading "Compacted".
Where they land depends on who started it:

- `native` (Claude's own compaction, mid-turn): at the event's position in the
  turn, appended to the chip run beside it, or as a chip row of their own when
  nothing chips beside them.
- `manual` (a `/compact`): directly below the `/compact` bubble; a Codex or Pi
  chat shows no such bubble, so there they follow the last turn, as for `idle`.
- `idle` (the sweep): after the last turn, below its reply, or appended to its
  last chip run when it ended with no reply. In a Claude chat the sweep's
  `/compact` lands too, and the page pairs it with the idle compaction it
  directly precedes (running or landed): it shows no bubble and opens no turn.

A step's calls live inside its collapsible step node, so a compaction that
lands while a step is open does not join them: its chips follow that step's
node as a chip row of their own. The event never opens a turn of its own. Either chip opens the tool chips'
detail panel, titled with that chip's label and glyph, on a sentence saying why
it ran. Under a dashed rule, the start chip's panel then shows the sweep's
`/compact` when the page paired one with it, and the finish chip's the summary,
in an output pane clamped like a long tool output.

**Why a chat was compacted.** The start chip is named for the event's
`compaction_cause`, and the panel's sentence says why:

- `idle` (the sweep): "Compacting while idle…"; "Compacted while idle to keep
  replies fast and cheap. Change this under Auto-compact in the model menu."
- `manual` (a `/compact`): "Compacting as requested…"; "Compacted because you
  asked (`/compact`).", with `/compact` in the chat's inline-code style
- `native` (Claude's own compaction, from the hook's recorded trigger):
  "Compacting to free up context…"; "Your agent triggered compaction. You can
  ask it about its current setting, or tell it to change it."
- unknown: "Compacting…"; "Compacted to keep replies fast and cheap. Idle
  compaction is under Auto-compact in the model menu."

The finish chip reads "Compacted" whatever the cause, since the start chip
beside it already names it.

The sentence is composed by the page from the cause. It is not part of the
event, so the transcript, the events API, and the agent never see it. A finish
chip whose event carries no summary, and a start chip with no `/compact` paired
with it, open on the sentence alone.

The cause is what the app saw while the compaction ran, else what it asked for,
else the request it recorded in the agent's `compaction_request.json` within the
10 minutes before the compaction finished, else what a `last_compaction.json`
written in the last five minutes says. The request file is what keeps a sweep's
compaction reading `idle` after the app restarts, since the sweep's `/compact`
leaves `last_compaction.json` saying manual. The cause is attached in memory as
the event is stored and streamed, so a page reload keeps it, but a compaction
older than 10 minutes when the app first reads it has no cause and shows the
unknown text. The page then cannot tell the sweep's `/compact` before it from a
typed one, so that `/compact` shows as a bubble.

Under the chip row holding the latest idle compaction of whichever chat is open,
a notice says "Idle chats now compact automatically to keep replies fast and
cheap. Turn this off per chat, or for new chats, under Auto-compact in the model
menu." It shows until dismissed once, which records `is_autocompact_notice_shown`
in the workspace settings.

**Operating it.** The template turns idle compaction on with one line in
`.mngr/settings.toml`, leaving every other plugin key at its default:

```toml
[plugins.autocompact]
mode = "proactive_timer"
```

The sweep reads the mode on every tick, so one workspace switches idle
compaction off, without a restart, by overriding that line in its local layer
(`.mngr/settings.local.toml`); changing the template line switches it off for
every workspace built from the template. The Auto-compact rows, the notice, and
the status for other compactions do not know the mode and stay as they are.

```bash
mngr config set --scope local plugins.autocompact.mode disabled
```

To see the sweep compact a chat without a long conversation and an hour's wait,
lower the plugin's thresholds the same way. `epsilon_offset_minutes` is how long
before the cache expires the plugin compacts, so 60 makes any idle chat stale at
the next tick after it finishes a turn. Remove the keys from
`.mngr/settings.local.toml` afterwards.

```bash
mngr config set --scope local plugins.autocompact.min_context_tokens 0
mngr config set --scope local plugins.autocompact.epsilon_offset_minutes 60
```

Each request, toggle change, and status change writes an `autocompact: ...` line
to the chat service log (`/var/log/supervisor/chat-stderr.log`).

## Ways out of a failure

Where a failure has a way out beyond trying again, the page offers it as a
button beside the failure.

**Switch provider.** For a failure the provider or the account is behind. It
opens the provider chooser with the failing account listed but refused
(`frontend/src/views/provider-switch.ts`), and what happens with the account
signed in to or picked depends on where it was pressed:

- On the page of a chat whose create failed, beside "Try again": the chat is
  launched on that account.
- On the composer's notice for a send whose agent could not be started
  (`agent_start_failed`): the chat is switched to that account, as a provider
  row in the model menu switches it (a rebind or a handoff, above). The
  message of a refused send stays in the composer. A failed turn's card offers
  its own switch (its "Switch to another provider").

It is not offered where another provider would not help: a send nothing
answered, a conversation too long for the model, a half-done delete, an agent
that ran on its account until it went down (`agent_unreachable`).

**Ask an agent to fix this.** When a chat cannot be created or its agent
cannot be started, the cause may be the workspace itself (a full disk, no
memory left), which a new chat would meet too. So the page of a chat whose
create failed, and the composer's notice for a send to a chat whose agent
would not start for the send, was down and would not come back, or whose
create failed (`agent_start_failed`, `agent_unreachable`,
`chat_not_started`), offer it only when another agent chat exists, and send
the task there: to the main chat when it is an agent chat, else to the agent
chat messaged most recently, and never to the failing chat (`chatToAskAbout`
in `frontend/src/views/ask-running-agent.ts`). The task is the one every "Ask
an agent to fix this" sends (`askAgentToFix` in `workspace_ui`: what failed,
the details, what to do, written as Imbue Studio about the user), behind
`/assist`, so the agent runs the workspace's assist flow as it does for an ask
through the shell. The shell writes that command for every ask that passes
through it; this one never does, so the chat app puts it in front itself
(`assistRequest`). It is sent as a message through
`POST /api/chats/<chat-id>/message` rather than through the shell, whose ask
may create a chat for it, so these failures never offer the shell's ask, which
every other failure that owes help offers: with no other agent chat the ask is
withheld and "Report a bug" stands in its place, and a Try again on the
failed-create page that fails again offers nothing beside the page's own
remedies. The button reads "Asking an agent…" until the send is answered, and
the page then shows the chat the task went to. A failed chat that names no
account offers neither button, since a sign-in is what it needs ("Choose a
provider").

A send that was refused leaves the user where they were. Its sentence is
shown beside another chat's failure, so it leads with the chat that was asked
(`Couldn't ask "<chat>".`, then the send route's own sentence where it speaks
only of that chat's agent or the workspace; a sentence about the message box,
which an ask never sat in, gives way to "It is no longer here." for a chat that
is gone and "The request didn't reach it." otherwise, and goes behind See
details), and its
details are headed `Asking "<chat>":`. The shell never sees this ask, so the
page tells a refused one itself, as the shell tells its own: in a lasting toast
(`ask-running-agent.ts`). One refused with a failure that owes help offers
"Draft it in a chat", which leaves the same request unsent in a chat's message
box (the shell makes the draft, and writes `/assist` in front of it), and
"Report a bug"; one refused for a reason that owes none (the chat that was
asked is waiting on its terminal, nothing answered) is only there to ask again.

**The failed-create page.** Its sentence is picked by the failure's kind
(`failure_kind` on the provisional chat, `CreateFailureKind` in `models.py`),
which the chat app reads from what `mngr create` printed (`create_failure_kind`
in `chat_handoffs.py`). A Codex create whose plugin installer
(`system/scripts/codex_update_plugin.sh`) refused prints the installer's
`codex-plugin-install-refused` marker, and its page reads "This chat's agent
couldn't be set up."; any other failure reads "This chat's agent couldn't be
started." Its "Report a bug" (where the shell opens one) files the page's
sentence and what mngr printed. It stands in the ask's place where the page has
no agent to ask (no other agent chat exists); a refused ask is told in its own
toast, with a bug report of its own. A failed chat that names no account offers
neither. A switch's failed create (`frontend/src/views/HandoffFailedNotice.ts`)
names the harness it could not start and is not worded by kind.

While a retry or a restart from the composer's notice runs, the notice's other
buttons wait.

**A conversation too long for the model** (`api_error_kind:
context_too_long`). The failed-turn card offers "Start a new chat", on the
account a new chat would start on, and, where the chat's agent can compact,
"Compact", which sends `/compact` to the chat as a typed one is sent
(Compaction, above; `frontend/src/views/failed-turn-remedies.ts`). A conversation over the limit may
be too long to compact as well, so both buttons stay under the turn whatever
comes of it: a `/compact` the chat app declines says so in a neutral notice
over the composer, and one that fails is told there too, with Try again unless
nothing answered it.

These two are left out of a subagent view: they act on the chat, and the turns
a subagent view shows are not the chat's own.

## Provider accounts

Accounts live under `~/.minds/accounts` (`accounts.py`): one folder per
signed-in provider account plus an index, minted by the sign-in flows
(`harnesses/auth_flows.py`) the chat page's provider chooser drives. The
index's models and its reader are the `ai-integration` library's
(`ai_integration.account_index`), whose model calls read the same file; the
chat raises any index that reader refuses as an `AccountError`. So are how an
account is numbered and labeled, the default-account rule below, and which
lanes there are with each one's provider, harness and key providers
(`ai_integration.account_types`); `harnesses/lanes.py` adds how each signs in. A chat
binds to an account when it is created and moves to another only through a
switch (a handoff or a rebind, above). A launch that names no account (the
launcher, a desktop shortcut, `workspace-layout open chat`) goes to the account
pinned as the default, else to the most recently used
one (the account of the latest sign-in, chat create, or switch). The user pins one in a chat's
provider menu, and a sign-in pins its own account when it lands while the first run's provider
page is still owed and nothing is pinned (`commit_account`'s `is_default_when_none_pinned`), so
the provider connected first on that page stays the default whatever is connected after it;
removing the pinned account clears the pin. Pressing
another account in a chat's provider menu switches the chat to it (through the dialog, or at
once for a chat with nothing to hand over -- see the switch above).

A sign-in in flight ends, its CLI with it, when the chooser closes, when its
page goes away (the page sends the abandonment on `pagehide`, as a keepalive
request), and otherwise at its method's deadline (`flow_deadline_s` in
`harnesses/lanes.py`), so a page that dies without a `pagehide` leaves its CLI
running until then.

Removing (signing out of) an account deletes its credential files and its index
row; its chats keep running, since their harness already holds the credential,
but take no more of the user's messages. The message route and the intake answer
409 with `kind: account_signed_out` for a chat whose `account` label names an
account the index no longer has (a send held for a chat already switching is
still held), and the composer shows "Choose a provider" in place of the input
until a switch to another account is armed. A notice the chat app delivers for
the agent's own secret request still goes through.

A Claude or ChatGPT sign-in finishes in the user's own browser. The CLI (`claude
auth login`, or a short-lived `codex app-server` for ChatGPT) runs with
`system/scripts/minds_browser_shim` as `$BROWSER`, which records the page it
would open; the flow offers it as `relay_url`, and the chooser hands it to the
minds desktop app (`minds:provider-sign-in` in the embed contract; the chat root passes the desktop app's answer, `minds:provider-sign-in-ack`, down to the chat page that asked, since the shell frames the root and not the page). The desktop
app opens the page and listens on the loopback port it calls back to, posting
the callback to `POST /api/accounts/flow/<flow_id>/callback`. That route takes
the flow's own callback once, replays it against the CLI here
(`harnesses/sign_in_relay.py`), waits briefly for the flow to settle, and
answers with the flow's status and provider name; the desktop app turns that
into the page the browser ends on. The CLI's own answer is not passed back,
since claude sends the browser to its success page before its token exchange
has succeeded. When a flow ends the chooser sends `minds:provider-sign-in-end`,
so the desktop app frees the port.

Claude's CLI draws its callback port at random, so the desktop app may find
something on the user's machine already answering there (a Docker container's
published SSH port, say). It then answers `reason: "port_taken"`, and the
chooser starts the same sign-in again for a fresh port, trying up to three
ports in all before it falls back as below. A fresh sign-in that lands on a
port already found taken falls back at once: ChatGPT's CLI (codex) listens on a
fixed port, so a ChatGPT sign-in whose port is taken is started only once more.

A chrome with no computer behind it, as Imbue Studio in a browser, cannot listen
on a port of the user's machine, and says so before any sign-in
(`declinesProviderRelay` in `minds:embedder-capabilities`, which reaches a page
in the shell's handshake, and the first run's provider page, which the shell
greets with none, as that message itself, repeated to it once it has loaded).
Under such a chrome the chooser asks for no relay. It opens a browser tab at
the click that asks for the sign-in, which is when a browser allows one, and
shows the sign-in's page in it once the sign-in has started and says where that
is; the chooser is then on the step that takes the code. A click outside the
chooser that opens it on one sign-in (a tile of the first run's provider page,
"Sign in again" on a failed turn's card) opens that tab itself and hands it over
(`signInTab` in the chooser's intent), since the chooser loads its lanes before
it starts the sign-in. That click goes by the lanes itself, to open no tab for
a pasted key, and a chat's page otherwise loads them only with its chooser: it
asks for them when it draws that card. A sign-in that does not start closes
the tab, and a browser that opens none leaves the link to the page as the first
step.

Every way in stays reachable. With no desktop app to relay, Claude falls back to
pasting the code its page shows, and ChatGPT to its one-time-code login. While
the browser is out ("Finish signing in to <provider> in your browser", with
"Try again", which reopens the same sign-in page, and "Try another way"), "Try another way" shows Claude's code steps for the same
sign-in (the CLI takes whichever code arrives first) or starts ChatGPT's code
login, alongside the lane's other methods; a failed sign-in offers the same. A
Claude sign-in succeeds on the CLI's clean exit with its success line, or, if
the line was reworded, on its own probe; a denial the browser reports says
access wasn't approved (claude.ai's own Deny reports nothing, so the chooser
keeps waiting with Try again). A ChatGPT code login that cannot start says so
and offers trying again or an API key. "Sign in again" on an API-key
account asks for a key again; any other account signs in through its lane's
first way in (`reauth_method` on each account row). Signing in again
restarts the live agents bound to the account (by the `account=<id>` label described below),
and once a restarted agent is back, the message (or messages) its sign-in error
answered is sent to it again through the delivery the message route uses, so
the user does not retype it. Nothing is sent when the agent had already worked
on that turn before the sign-in failed, when the user has written since, or while
the chat is switching to another agent or account (or once it has switched).
Which messages a sign-in error refused goes by timestamp, on both the page
(`auth-recovery.ts`) and the chat app: claude can write the error into its
transcript ahead of the message it refused.

A Grok sign-in has no callback to relay. `grok login` runs with the account
folder as grok's home and its credential file as `GROK_AUTH_PATH`, with grok's
sign-in menu pinned off and the server's own `XAI_API_KEY`, `GROK_*` and
`CURSOR_*` variables left out. It prints Cursor's sign-in page and asks Cursor
whether the page was approved, so the chooser shows the page with nothing to
type back (`url_then_wait`) and waits, and the page can be approved from any
device. grok decides the outcome: its clean exit with its "Signed in" line
succeeds (on a reworded line, `grok whoami` decides), and its "Sign-in failed"
line is the failure shown. grok itself waits on the page for longer than the
flow's own deadline, which ends an unapproved sign-in. A grok chat binds to its account by
`GROK_AUTH_PATH=<account>/auth.json` in its env file, which every agent on the
account shares; mngr copies the consent answers in the `config.toml` beside it
into each agent it provisions. In a grok chat, `/login` and `/logout` open the
provider chooser instead of being sent, since grok's own would sign every agent
on the account in or out.

A Gemini account runs on the Antigravity CLI (agy) and holds one of two
credentials. "Continue with Google" and "Use a Google Cloud project" drive bare
`agy`'s own sign-in menu, which writes agy's OAuth token into the account
folder; the probe that decides them is `agy models`. "Use an API key" writes the
pasted key to `gemini_api_key` (0600) in the account folder
(`harnesses/antigravity/account_binding.py`), since agy reads no key file: it
runs on a key only when `GEMINI_API_KEY` is exported and its `modelProvider`
setting is `gemini`, so whatever runs agy on the account (the model list, and an
agent's launch at every start) passes both. agy lists models for any key, so a
pasted key is checked with Google's API instead (`GET
generativelanguage.googleapis.com/v1beta/models` with the key in
`x-goog-api-key`): a 400, 401 or 403 fails the sign-in and puts the account's
previous credential back, while any other answer, or no answer, keeps the key.
The same field takes env-file lines for a key behind a proxy: `GEMINI_API_KEY`
and `GOOGLE_GEMINI_BASE_URL`, the host root the proxy serves the Gemini API
from. The endpoint is kept beside the key in `gemini_base_url`, agy is started
with it exported, and the check asks it rather than Google, so a proxy that
does not serve the model listing (a 404) keeps the key unchecked. A bare key
pasted over such an account removes the endpoint.
A sign-in outranks a key, so each way in removes the other's credential: a
pasted key deletes the token, and a Google sign-in deletes the key and its
endpoint. An agent's
token link points at the account's token path either way, and is how its launch
finds the key, so a changed key reaches a chat when it restarts, which signing
in again does.

A failed turn (`is_api_error` or `is_auth_error`) renders as a card
(`provider-error-card.ts`): "Couldn't reply", the chat's provider mark, a
plain-language title and line chosen by the failure's kind, its ways forward as
buttons, and the harness's own failure text folded under "Show the provider's
message". A sign-in error offers "Sign in again" and "Switch to another
provider"; a usage limit offers the switch, and a retry once it resets; any
other failure offers the switch as a secondary way forward (a provider fault,
overloaded or a server error, says to try again in a moment and that it is not
an Imbue Studio problem, and a rate limit to try again in a moment), and its
chooser names the chat's own account "Current". Every switch but a sign-in
error's goes once the agent has replied since the failure, which says the
provider answers again. A switch the card begins does not wait for the next
send: a rebind (or a move off a signed-out account) is carried out once the
account is picked, and a handoff once its dialog is confirmed, with nothing to
say. The agent the chat lands on is told to carry on with the work the failure
stopped, by the rebind's `<account-switch-note>` or the handoff prompt.

A turn that failed because the account's plan ran out (a 5-hour, weekly or
monthly limit) is not a sign-in error: signing in again would not lift it. It
reads as a usage-limit error (`api_error_kind` `usage_limit`), whose switch
opens the chooser with the chat's own account refused as "Limit reached". When
the harness states when the limit lifts (`limit_resets_at`, from Claude Code's
`apiErrorParams.rate_limit_info.resetsAt`), the card says so in the user's time,
and once that time has passed the card gives way to a neutral "Usage limit
reset." line that offers the refused message again, the way a sign-in error
does once its account has signed in again ("Signed in again.", above).

While such a limit is still to reset and the failure still has a message to
send again, the card also offers "Retry when the limit resets"
(`PUT /api/chats/<chat-id>/limit-retry` with the failure's `failed_event_id`;
`DELETE` calls it off). The chat app keeps the retry in the chat's folder
(`limit_retry.json`, `limit_retry.py`), so it survives a restart and runs with
no page open, and reports it on the snapshot (`active_agent.limit_retry`) until
it has run: the card says when the message will be sent and offers "Don't
retry", and the reset line says the message is on its way. A minute after the
reset it sends the refused messages through the sign-in resend's path, unless
the chat has moved on: a later message of the user's, a reply, or a switch to
another agent. A retry that lands before the provider lifts the limit is
refused again as a new failure, whose card offers its own retry. Only Claude's
failure record carries the reset time as a field: codex's says it only in its
text, and the chat app does not yet read the reset codex's rollout reports in
its `token_count` events' `rate_limits`, so the other harnesses offer no retry
yet. Each harness says it hit a usage limit its own way: Claude Code stamps the record
`apiError: "usage_limit_reached"` (its `error` and status are a rate limit's),
codex tags the turn `usage_limit_exceeded` (its parser reads codex's wording
when the tag names no kind), and grok, pi and agy say it in their
error text, which each one's parser reads in its own wording.

A sign-in error only shows to someone looking at the chat, so the chat app also
tells the Imbue Studio app's feed (`sign_in_notices.py`,
`imbue_studio_notifications.py`). A chat's refusals form a run, from its first
live reply flagged `is_auth_error` to its next reply that is not, and only the
run's first refusal is posted: one notification as the chat's own agent, so a
click opens the chat, carrying the chat's watchers as `watched_by`, so a reader
already in the chat gets no toast. The backlog a watcher reads when it starts is
history and is never announced.

Only the workspace's owner can deliver a relayed callback: the callback route
answers 403 to a request whose `X-Imbue-Identity` says `owner: false`.

The same default reaches every `mngr create` in the workspace that names no
harness and no account -- workers, automations, the caretaker, and the bare
create the Imbue Studio app's chats fall back to on a template whose script has no
create mode -- through `.mngr/settings.local.toml`, mngr's
git-ignored local config layer (`create_defaults.py`). The account store writes
it on every index write and at boot: `[commands.create]` with the default
account's harness as `type`, its binding (`env__extend` for claude and grok, an
`extra_provision_command__extend` credential link over `$MNGR_AGENT_STATE_DIR`
for codex, agy and pi) and the `account=<id>` label a re-auth restarts agents
by (only the live ones; a stopped agent picks up the new credentials when it
next starts). The pin and the most recently used account stay in `index.json`;
the file is derived from them and nobody is expected to edit it, though keys
outside the managed ones survive every rewrite. With no usable account the
managed keys are removed, and a create in the workspace is then refused by
`system/scripts/require_create_account.py` (mngr's `pre_command_scripts.create`
entry in `.mngr/settings.toml`) with a message that says to sign in.

A chat created from outside the workspace with an `auto_open` or `assist` label
(the Imbue Studio app's update and help chats) has its window surfaced by this app
(`auto_open.py`): when the agent appears, the app asks the shell's `show` op for
the chat root on the chat in every connected client, allowing no other window to
be moved to it, so the shell raises a window already showing the chat, else
points this app's pinned window (the avatar's chat) at it, else opens a chat root
window. It holds the request until a client is connected if none is, and keeps
both the chats still owed a window and the ones already shown in
`data/.apps/chat/auto_opened_chats.json`, so a restart neither re-pops a window
nor loses one still owed. The open is held for as long as the chat exists, so a
chat started while nobody was connected still gets its window whenever someone
finally connects. The one
exception is a workspace with no ledger to read (its chats predate this app
keeping one, or the file was lost): every labeled chat it already has is adopted
as shown, since a window for each is worse than missing one.

A recurring chat (above) is owed its window again at every recurrence, the
first included: each commit asks the same reactor (`request_open_again`), which
drops the chat from the ledger and owes it its window again, held as a labeled
chat's is, so recurrences that pass while nobody is connected raise it once,
and one still owed when this app restarts is raised when a client connects.
The window earns the chat no protection from the memory guard.

## Cloud connections

A Claude subscription or a ChatGPT account can have third-party services connected on the
provider's own side (claude.ai connectors, ChatGPT apps), which claude and codex load as MCP
servers the provider hosts. The workspace turns that off for every agent, because those connections reach
a service without the latchkey gateway and the permissions granted there. One line of the host's
env file is the switch for both harnesses (`.mngr/settings.toml`): `ENABLE_CLAUDEAI_MCP_SERVERS=false`,
which Claude Code reads itself and which each codex agent is started with as
`-c features.apps=${ENABLE_CLAUDEAI_MCP_SERVERS:-false}`, over the `features.apps = false` in its config.
mngr sources the host's env file at every agent start and never rewrites it. A permission card can offer the way around
(`cloud_connections.py`, `harnesses/cloud_connections.py`).

When an account signs in, the chat app asks its provider once, on a thread of its own, which
connectors the account has connected, and keeps the names in the account's folder
(`.cloud_connections.json`), each with the address of the MCP server behind it where the provider
tells it: claude's from the endpoint Claude Code itself reads, with the token a subscription sign-in
leaves there (name and address), and codex's from `app/list` on a short-lived `codex app-server`
bound to the account (name alone: every app is reached through the one server OpenAI hosts). The list is never read again, and a read that fails keeps nothing, so no
offer is ever made for that account. An account signed in before this existed has no list until
it signs in again.

The card of a pending request for a service asks `GET /api/chats/<chat-id>/cloud-connections`, with
`?scope=<scope>` for a service the gateway's catalog knows and `?domain=<domain>` for a custom
service (plus `&mcp_endpoint=<url>` when the request signs in to the service's own MCP server, the
`mcp` login flow). The offer is made when the chat's agent runs claude or codex, does not load its
account's connections yet, the request comes from the owner, and one of the account's
connectors is taken to be for the service, and the user has not already chosen to connect services
through Imbue Studio (below). The answer names that connector (`connector_name`), what the user
calls the account (`account_name`: Claude, ChatGPT), and every connector on the account, that one
first (`connector_names`), which is what the dialog lists.

A connector is for a catalog service when it is named like it: its name contains the service's
catalog key read as words and without a trailing `-mcp` (`google-gmail` as "google gmail"), or the
catalog's display name without a parenthesized transport ("Notion (MCP)" as "notion"), whatever
the case. A custom service request names no service, only a domain, so a connector is for it when:

- its server's address has the host the request names, as its domain or as its MCP endpoint (only
  claude's connectors carry an address); or, failing that,
- it is named like the domain: every word of its name, less generic ones ("MCP", "API", "com"),
  is a whole label of the domain other than the last, or those words run together are one. So
  "ClickUp" is for `api.clickup.com` and "Google Drive" for `drive.google.com`, while "Google
  Calendar" is for neither that nor `www.googleapis.com`, and "Box" is not for `api.dropbox.com`.

This leans towards making no offer: a service whose API lives on a domain that does not carry its
name, or whose connector's name says more than its domain, is not matched. Whether an
agent loads the connections is read each time off the switch and the agent itself: the switch is
on, and the agent's process started after the host's env file was last written (the marker its
harness touches at each start). So a chat that was running when another chat turned the switch on
is still offered it, and taking the offer there only restarts it.

The switch is the host's line, not one in an agent's own env file, because the host's value wins
for a claude agent whatever its own file says: the interactive shell it is launched from sources
the host's file again (`~/.bashrc`) after mngr has applied the agent's. The variable must stay out
of the agents' own files, since the codex daemon's shell reads those last.

The offer adds nothing to the card. While it stands, the card's "Review & respond" opens a dialog
of the chat's own first (`CloudConnectionsDialog.ts`) instead of the request's review: "Use your
Claude connectors?", the services the account already connects to, and two options with one
Continue button, with the recommended one chosen to begin with. Closing it without answering
answers nothing.

- "Re-connect through Studio" (marked as recommended) is
  `POST /api/chats/<chat-id>/cloud-connections/decline`: the choice is kept in the chat app's data
  directory (`cloud_connections_choice.json`), the workspace's switch is turned off if another chat
  had turned it on, no card of the workspace is offered the connectors again, and the dialog goes on
  to the request's own review. The route answers 403 to a visitor, 404 for an unknown chat, 409 on a
  preview, and 500 when the switch cannot be written.
- "Use existing Claude connectors" is
  `POST /api/chats/<chat-id>/cloud-connections/enable` with the request's id. That turns the
workspace's switch on (for every agent that starts from then on: new chats, restarted ones, and
background agents, each with the connections of the account it runs on), removes the
permission request from the gateway (`DELETE /permission-requests/<id>`, which Imbue Studio hears
of), restarts the chat's agent, since both harnesses read the switch as they start, and sends it a
notice saying what happened. The notice carries the permission-resolution tag with a verdict of
its own (`cloud_connections`), so the page draws no row for it and the card reads "Cloud
connections enabled instead". Messages queued for the agent are sent again after the notice, and
the choice is kept in the same file (`CLOUD`). The
route answers 403 to a visitor, 409 for a chat that already loads the
connections, is switching agents, or is a preview, and 500 when the switch cannot be written or
the agent will not restart; the switch is written before the restart, so a failed restart still
takes effect on the agent's next start. A card that a previous recurrence of a recurring chat
(above) left pending is a late answer: taking its offer turns the switch on, keeps the choice and
withdraws the request, and restarts and tells no agent, whatever the chat's agent loads.

A chat that was running when the switch was turned on, from another chat's dialog or from the
setting below, has none of the connections until it restarts, and the workspace has already
answered. Its offer says so (`is_restart_only`), and its card asks nothing: "Review & respond" opens
the request's review as it always did, and a second button beside it, "Restart chat to use Claude
connectors", is the same `enable` POST, which there leaves the switch as it is, withdraws the
request, and restarts the chat.

The same choice is a setting, for a settings page outside the chat (Imbue Studio's).
`GET /api/cloud-connections` answers `is_enabled`, the workspace's switch.
Off covers both a user who chose to connect services through Imbue Studio and one the dialog has
yet to ask. `PUT /api/cloud-connections` with `{"is_enabled": true}` or `{"is_enabled": false}`
writes the switch and keeps the choice that goes with it, and answers the setting as it then
stands. Turning it off there is the choice of Imbue Studio, so no card offers the connectors
afterwards, even for a user the dialog never asked: a settings page should send it only when the
user changes the setting. It restarts no agent, so a chat that is running keeps what it started
with until it restarts. Both answer 403 to a visitor, and the PUT answers 409 on a preview.

Whether the workspace is shared makes no difference to any of this: the owner can turn the
connections on, and is asked about them, in a workspace other people or visiting agents are
admitted to. Only the owner is ever asked or can change the setting, but an agent that loads the
connections uses them for whoever it takes a message from.

A client outside the workspace cannot call this app, so the manifest names the path as
`cloud_connections_path`, and the shell's workspace routes (`GET` and
`PUT /api/workspace/cloud-connections`, for the owner alone) pass a read and a write there over
loopback. That is the route a settings page calls, in the desktop app and on the web alike.

## Dictation

The composer dictates (the workspace-voice-input spec in the mngr repository):
a mic button left of Send, and Cmd+Shift+M (Ctrl+Shift+M off a Mac) anywhere in
the chat page, turn speech into text on the user's own device. The speech model
(Moonshine Base on a desktop; Moonshine Tiny, lighter and half the download, on
a phone or tablet, told by a finger being the primary pointer) is downloaded by
the page from Hugging Face at a pinned commit, checked against its size and
SHA-256, kept in the browser's Cache Storage for the workspace's origin (one
checked copy, which the browser evicts under storage pressure like any site's
and which is checked again on every read), and run in a SharedWorker every chat
page of the workspace shares for as long as any of them is open; the workspace
stores and runs nothing for voice. Every device runs the model's 8-bit weights
on WebAssembly, on the CPU: 66.9 MB for Moonshine Base and 32 MB for Moonshine
Tiny. While a dictation runs or the model's load is shown, the page holds a screen wake lock
(`frontend/src/models/screenWakeLock.ts`), so a phone's screen does not dim and
lock mid-sentence while the person speaks without touching it; the lock is best
effort, asked for again when the page comes back into view, and nothing is said
when a browser refuses it. The root's inner frames, like the shell's, allow it
beside the microphone.
Silero VAD splits speech into utterances, and a bounded streaming window keeps
every inference job short, so dictation has no length limit. The words land at
the caret, fitted to the sentence around them; the unfinished tail is rewritten
in place, and only final words reach the saved draft. The box is read-only while
listening; Enter or Send finishes the words first and then sends; Escape drops
the words that are not yet final.

Imbue Studio in a browser frames a workspace without the microphone until the
user allows it for that workspace, since the browser would let one Allow given
to Studio reach every workspace it shows, and says so with its capabilities
(`grantsMicrophoneOnRequest` in `minds:embedder-capabilities`, which reaches a
page in the shell's handshake). Under such a chrome the page's shell connection
asks the chrome for a microphone the frame refuses (`minds:request-microphone`,
`connectToShell` in the library's `app_contract.ts`), and the dictation says
Imbue Studio asks first (`frontend/src/models/microphoneRequest.ts`), instead of
saying the page cannot listen here. Studio asks in its own prompt: on Allow it
loads the workspace again with the microphone, and after a refusal a later press
asks again, unless the user had Studio remember the refusal.

The speech model's load and dictation are two things. The model is the page's:
one managed load, kept in step across the workspace's pages by the worker that
holds the model. Dictation is the composer's, needs the model loaded, and loads
nothing itself. The mic shows one of six states, named by its
`data-dictation-state`:

- `load-needed`: the model is not loaded. The glyph sits faint with a warning
  badge on its corner, and the tooltip says what a press has to do before it
  dictates: the one-time download with its size, when the page's own Cache
  Storage does not hold the model's files, or the load of files already here.
  A press means the whole of it: it asks for the model, shows its load, and
  goes on to dictate when the load ends.
- `loading`: the load is shown. The mic eases into a `Loading voice model` label
  with the download's progress as a bar under it. The box around it is left as
  it is: the text box stays live, so a press or a tap in it sets where the
  dictated words will land.
- `ready`: the model is loaded, and a press dictates at once.
- `starting`, `listening`, `stopping`: a dictation is running (a spinner while
  starting and stopping, the neutral pressed tint with its capsule filling to the
  input level while listening). Two short bell tones say when the microphone is
  open.

A shown load can be dismissed: a press on the label, Escape, the mic's shortcut,
text entered into the box, or the page going out of view. A press or a tap in
the text box alone dismisses nothing, and neither does a press right behind the
one that asked for the load, which is that press landing twice. Dismissing calls
off the dictation the load was to go on to, but not the load: it runs on with
the mic `load-needed`, and a press shows it again from where it has got to.
After a dismissal made on the label, with the shortcut or with Escape, the text
box takes the focus on a desktop; a touch device's focus stays where it is, so
no keyboard comes up unasked. A load that ends while shown goes straight on to
dictation, with no second press; one that fails is told in a notice over the
composer, whose Retry asks again. A load that ends after a dismissal turns the
mic `ready` with no sound and no notice, and starts nothing; one that fails
then says nothing. A model loaded from another page of the workspace turns this page's mic
`ready` as well. Until a page has found out the model's state as its composer
mounts (five seconds at most), the mic is drawn `ready`, so a loaded model never
flashes the badge.

A problem with the microphone or with words that could not be transcribed is
told in the same notice. The library is `system/libs/workspace_voice/` (its
README has the pieces); `frontend/src/views/DictationButton.ts` draws the mic
and the notice, and `MessageInput.ts` follows the page's speech model, drives
the dictation, and writes its words. The page's policy admits the model's
WebAssembly (`'wasm-unsafe-eval'`) and Hugging Face's hosts (see
`create_application`), the manifest declares `uses_microphone`, and the root's
inner frames allow the microphone. A page the root frames has the root open
the microphone and create the voice detector for it (`models/dictationRoot.ts`,
`root/rootDictation.ts`): Safari reuses a microphone grant only for the frame
that received it, and the root's frame outlives the chat pages it frames, so
switching chats asks for the microphone once. The detector's model runs in the
workspace's speech engine worker, on the speech model's own runtime, so a
workspace starts one WebAssembly runtime for dictation. The root releases a
page's detectors when that page's frame goes. For a
side-by-side evaluation, a browser's `localStorage` may name another registered
engine under `workspace-voice:engine`.

Speech recognition mishears, so a message sent from a draft that dictation wrote
into tells the model so: it ends with a dictation note, a short paragraph in a
`<dictation-note>` tag pair set off from the words by a blank line (and ahead of
the attachment block, which has to end the message). The composer keeps one mark
per chat's draft, in `localStorage` under `message-dictated:<chat id>` beside
the draft itself: set when final words land, kept through edits and partial
deletes, and dropped once the box is emptied or the message is sent. A message
put back in the composer (a failed send, a draft the switch dialog handed back)
is marked again, and queued text returned to it comes back without its notes and
marks the draft instead. A slash command or bash-mode input is sent without the
note, since a harness reads one only as the whole message. The note is for the
model alone: the agent receives it and the transcript keeps it, while every
bubble that shows a person's message, the tray's notification bubbles, the
notification the owner gets for a mention, and the chat-naming prompt take it
out by its tags.
`frontend/src/models/dictationNote.ts` holds the note and the marks, and
`imbue/chat/dictation_note.py` the backend's half.

## Development

```bash
# Backend, from the repo root (the app's data paths are relative to it)
.venv/bin/chat-app --no-register

# Tests
cd system/apps/chat
uv run --no-sync pytest                   # skips the browser, real_claude and real_codex tests
uv run --no-sync pytest -m ''             # everything, as CI runs it
uv run --no-sync pytest --no-cov -m browser   # just the browser tests
```

The suite fails any run that covers less than 75% of the app, so a run of only
some of its tests needs `--no-cov`. A browser test file named without `-m ''`
or `-m browser` runs nothing: pytest reports "N deselected".

`--no-register` boots the app without re-pointing the live chat row in the
registry, for a throwaway boot on another port (`CHAT_PORT`).

`--preflight` is the update apply's throwaway boot (`.agents/skills/update-self`):
the app imports, builds, and serves `/api/health` but reconciles no accounts (the
boot sweep reaps sign-in processes), starts no agent manager (so no follower of
the observer, session sweep, or memory prioritizer), and registers nothing. The
apply boots the merged chat this way on a free port before restarting the live
services, since this is the process that imports mngr and the harness plugins, and
refuses the update when it cannot come up.

`--secondary` is a second chat beside the live one, the preview of a proposed
change: it follows the same observer, reads the live accounts, and tracks every
agent the live chat tracks, but reconciles no accounts, writes no memory scores,
runs no automatic compaction, resumes no unfinished switch, stops no archived
agent it finds running, opens no windows, reports no client activity to the
shell, marks no chat read in the Imbue Studio app, and registers nothing. Sends
from it are real, but a switch to another account is refused, since it would write the chat's
record into the scratch copy only, and so is an answer to a secret card, since the
answer belongs to the live chat. Point `CHAT_DATA_DIR` at a scratch copy of
`data/.apps/chat/` so its writes (the message stamps, settings, chat records, and
secret requests) never land in the live chat's data.

The frontend lives in `frontend/` and builds into `imbue/chat/static/`; see
`system/apps/README.md` for the shared frontend library and the npm
workspace every frontend belongs to.

## Presence and watching

Each chat page reports its presence to `POST /api/chats/<chat-id>/presence`
(`presence.py`; the contract is `docs/system/blueprint/desktop-interface/contracts.md`
section 7, "Chat presence"): whether it is shown, whether its document has focus,
and, at most every 20 seconds, that a person pressed a key or the pointer in it,
keyed by an instance id the page mints once per load, so two pages of one chat never
overwrite each other, and numbered in the order the page sent them, so a report that
arrives after a later one from its page is dropped. A page is *watching* its chat
while its last report is shown, focused, and under 90 seconds old;
`GET /api/chats/<chat-id>/watchers` (loopback only) lists the watching instances, and
the notify-user skill's script sends that list on with its notification so the Imbue
Studio app shows nothing to a user already reading the chat. When a report turns a
chat from unwatched to watched, the app is told the chat was read
(`imbue_studio_notifications.py`, through the latchkey gateway as the chat's current
agent, off the request thread).

## Who said what

Every request reaches the chat app with the shell's `X-Imbue-Identity` header
(`identity.py`; the keys are `imbue.app_sdk.identity`): the owner, a signed-in
person the workspace is shared with (`user:<id>`), or a visiting agent
(`agent:<id>`). A present header that does not parse is refused with 400; only a
missing or blank one reads as the owner (an in-workspace caller, such as a
script), and only from loopback under a loopback `Host`, since the workspace's
own browser is on loopback too; a request a browser marks as a page of another
origin's is refused with 403 before any route runs (the request guard every app
installs, `imbue.app_sdk.request_guard`). Every route that delivers a person's words attributes them the same
way: the message route, a new chat's first message (the create's and the
new-chat intake's), and the message that confirms a switch. A send from anyone but the owner is delivered
to the harness as `[from: <name>] <text>` when the harness the words are for reads
a prefix (`authors.py`; an agent's chat does, a room does not, the harness being the
switch's target while one is in flight, the room being created for a chat with no
agent yet, else the active agent's; never for a slash command or bash-mode input,
which the harness would not understand prefixed), and every sender a proxy vouched
for, the owner's page included, is recorded in the chat's `authors.jsonl` beside
its transcript: the message id, the sender's key and name, and the hash of the
delivered text. The owner's sends are never prefixed, and a request with no header
is delivered as typed and recorded nowhere. A send to an id the app does not know
(no listed agent, no chat being created) answers 404 before anything is written.
When the transcript's `user_message` events are
read (the backlog, the live stream, `GET /api/chats/<chat-id>/events`), each is
stamped `author` and `author_name` from the nearest annotation whose hash matches
its text, else from a `[from: <name>]` prefix the harness kept (a turn merged from
several queued messages), else not at all: an unstamped turn is the owner's. The
prefix is stripped into `display_body` so the page never shows it; the
terminal view shows the pane as it is. A message the page shows before its turn
exists is drawn under its sender the same way: each of the harness queue's entries
(`active_agent.queued_messages`) is joined to its annotation like a turn and gets the
words behind its prefix as `display_body`, and each send held while the chat
converges (`handoff.held_sends`) or is being created (the provisional chat's
`held_sends`) is listed without the prefix and with the author of the annotation
recorded under its message id.

The page draws its own turns on the right and another person's on the left under
their name and picture, from two routes: `GET /api/me` answers the page's own
participant key, and `GET /api/participants` relays the shell's roster
(`GET /api/roster` there; `roster_client.py` caches it briefly), with every
picture the shell serves from its own origin (a person's profile picture, the
workspace agent's avatar icon) rewritten to `GET /api/participants/<key>/picture`
(the shell URL's query kept, so a versioned picture stays cached), which the chat
app proxies from the shell -- asked at that path with the page's own query, its
caching answer relayed -- so the page needs no second origin.
A stretch of the agent's output -- everything it does until a person speaks or another
agent takes over -- sits under the workspace's name, once, with its picture beside the
first piece. Each message's prose is a grey bubble of its own. Its tool chips, step
timeline and the system notices among them sit on the chat between the bubbles, on the
bubbles' text edge, and its cards line up with the bubbles. One thin line threads the
stretch, through the chip icons, step bullets and notice ticks, stopping short of each
piece; the pieces sit 12px apart. The call the agent is running shows in its chip on the
line (the working dot, the harness's caption, and how long the turn has run); a call in a
step's work is said by the status line instead. Which call is running is the backend's
answer, the snapshot's `active_agent.running_tool_call` (set only while the state is
`TOOL_RUNNING`): the latest call of the current turn with no result yet, in the agent's own
conversation, so a call left unanswered when a new turn opens is over and a subagent's
calls are never the agent's. The status line is the stretch's last piece on the line
whenever it shows; the done mark sits just under the stretch. Under the latest message of
a chat that is not working, a line says when that message was, from either side and by
the transcript's own time ("Last message 3 days ago", the exact time on hover); it hides
while a turn runs, during a switch, while a message is on its way, and while the first-run
welcome comes in. A command a person
runs in bash mode (`!ls`) and its output are theirs, not the agent's: they stand on the
person's side and end the stretch (display `person_chip`). The reply the agent is still
writing, and a switch the transcript does not show yet, end the last stretch while it is
open, and open a stretch of their own after a person's turn or a switch to another agent.
A run of one person's turns names them once, over its first bubble ("You" for the
viewer's own); pictures are 24px.

## Rooms and mentions

A room is a second kind of chat (the multiplayer spec, section 7.3): a message log
among the workspace's people with no AI agent. Like every chat it is an mngr agent,
of the template's `room` type (`[agent_types.room]` in `.mngr/settings.toml`): its
process is the room's reader, `system/scripts/workspace_bare_scripts/room_agent.py`, which appends what
`mngr message <room>` types into its pane to the room's transcript, the common
transcript at `events/room/common_transcript/events.jsonl` under the agent's state
dir, which `mngr transcript <room>` renders. The chat app's `room` harness
(`harnesses/room/`) tails that one file and appends people's messages to it through
the room's harness session, so the chat routes serve a room as they serve any chat:
`/events` and `/stream` answer its messages as `user_message` events stamped with
their authors from the chat's annotations (a message the reader appended is the
workspace agent's), `/message` appends, and rename, delete, stop, start, presence,
and watchers work unchanged. A chat snapshot's `kind` says which a chat is, from
the harness its active agent runs; the main chat may be switched into a room and
keeps its star, though make-main never stars a room and the star never falls to
one. Agent chats and rooms are one list, one id shape, and one push.

A room starts from the awaiting chat's provider chooser ("Chat room (no provider)",
`POST /api/chats/create` with `"kind": "room"`), which the create guard
(`system/scripts/require_create_account.py`) lets through on no account; the
awaiting chat's provider chip opens that chooser, as does its first send while
nothing is signed in. A chat
converts to a room and back through the ordinary switch (`POST /api/chats/<id>/handoff`
with `"kind": "room"`, or with an account): a switch to a room is a fresh-start
handoff on no account, and a switch off a room takes the room's transcript as the
summary its successor reads, so a converted chat keeps its whole history as segments.
The workspace agent reads a room with `mngr transcript <room>` and answers into it
with `mngr message --start <room>` (a bare `mngr message` refuses a stopped room);
a visiting agent reads and posts through the chat routes
with its own identity.

A mention is `@<handle>` (`mention_parser.py`, section 7.1): the roster's handles as
the shell assigned them, `@agent` for the workspace's agent, and every chat's title
(spaces as hyphens, `@Main-chat`), resolved case-insensitively after the people;
`GET /api/mentions` answers the table a room's composer offers from its `@` popover.
A mention acts only in a room (`mentions.py`, section 7.4): a mentioned person's
pending mentions (`data/.apps/chat/mentions/<key>.jsonl`; `GET /api/mentions/pending`
answers the requester's own, `mentions_updated` on `/api/ws` says they changed) mark
the room's row with an `@` until a page of theirs watches it, and the owner is told
through the Imbue Studio app's feed as the room's own agent, so the notification opens
the room (a room the app cannot post as sends none); `@agent` or a chat's title sends
that chat (the main chat for `@agent`) the room's message as `[from: <name> in #<room>]
<text>` through the ordinary send path, and the room's snapshot names the chat in
`awaiting_chat_ids` (its row shows a working dot) until the workspace agent posts into
the room. In an agent chat a handle is a word the agent reads like any other, and the
composer offers no popover.

The Lounge (`lounge.py`, section 7.5) is the chat titled "Lounge", of either kind, that a
click on a person in the desktop's tray opens: found by title alone, so a Lounge converted
into an agent chat through the switch, or a chat the user named so, is the Lounge. A room
under that title is made the first time the roster the shell answers holds anyone besides
the owner (a person, an invited email, or a visiting agent; the roster is read once a
minute), and again when a click needs the Lounge after it was deleted or renamed, only
while no chat of any kind carries the title. The `lounge` intake target resolves to it,
making the room when there is no such chat; the manifest's `lounge` launch path
(`presets = {target = "lounge", is_draft = "true"}`, `mention_param = "message"`) is what
the shell runs with `@<handle> ` when a person's entry is clicked, so the mention lands in
the Lounge's composer, unsent. A secondary chat makes no Lounge (403).

Two coach marks explain the Lounge, each shown once per browser (`localStorage`, so every
person sharing the workspace gets them, and no setting records them; `models/loungeHints.ts`),
and only for a Lounge that is a room, matched by its title whatever the case. The first is
the chat root's (`root/loungeHints.ts`), at the Lounge's row the first time the list is seen
with the Lounge in it: "The Lounge is a room for chatting with the other people in this
workspace. Messages here don't go to an agent unless you @mention one." It waits for the
shell to show the root, for a dialog over the root to go, and in the phone layout for the
user to open the list's drawer, which it does not open itself. The second is the Lounge's own
page's (`views/LoungeHint.ts`), at its composer the first time the Lounge is on screen: "Type
@ to mention a person or an agent. An agent only replies when mentioned." It goes as any coach
mark does, and when something is typed or a message is sent. A Lounge opened before its row's
hint was shown (a click on a person in the tray) gets the composer's hint alone, which
records the row's as seen. Neither takes the place of a coach mark that is up (the New chat
button's, the send button's), nor the row's that of a New chat mark still on its way (in the
phone layout that one opens the drawer first); it waits for that one to go and is recorded
only once it is shown, while a mark the user asks for takes its place.

The tray's feed (`tray_feed.py`, sections 6.4 and 6.5): every message a person or a
visiting agent sends (the send route, an intake's send, a room's first message once it has
landed, a new agent chat's first message as its create is accepted) is posted to the shell
as a `message` (`POST /api/bubbles`, with the people it mentions when the chat is a
room), as is every post the workspace agent makes into a room (with the people it
mentions), cut to the bubble's length; the agent's turns in an agent chat are not posted.
A `message` hops its speaker's tray entry everywhere and raises a speech bubble
only on the clients of the people it mentions. Every notification a chat sends the user
is posted as a `notification` over the agent's entry, which raises a bubble on every
client not looking at the chat: the notify-user skill's script tells the chat app with
`POST /api/chats/<chat-id>/notification` (loopback only; `{"message", "title"}`, the
title shown as a prefix), whether or not the Imbue Studio app takes the notification.
The agent's room posts reach the feed through the session watcher a page's stream
builds (`ChatAppState.post_agents_room_posts`, in its `on_events`), which memory shedding
evicts, so they are posted for the rooms a page is reading: a post in a room nobody has
open posts nothing (the spec's section 11). And every chat-list push is
posted as what each chat is doing (`POST /api/chats-activity`), the last report posted
again once a minute, since the shell keeps it in memory alone and one restarted since the
last chat-list change would otherwise paint nothing on the agent's card. Both go through
`ShellLayoutInterface`, best-effort, on a thread of their own, the activity reports
coalesced; a secondary chat posts neither.

## Memory shedding

The chat app re-tags chat agents' `oom_score_adj` from live activity
(`oom_prioritizer.py`), fed by the pages' presence reports and by its own send
path, and keeps each chat's last-messaged stamp under `data/.apps/chat/` so a
restart seeds the ranking from real history. The app itself runs in the `chat`
band, just above the shell. A recurring chat whose status is `idle` sits at
`oom_priority`'s `IDLE_RECURRING_CHAT` (1000, which the guard takes first), whatever its windows,
presence or messages: a program started it, and its next recurrence replaces
its agent anyway. With any other status it is placed as any chat is, and so is
one whose key has a call in flight: that call is starting a recurrence on an
agent that may read `idle` while it starts, and a kill would fail it. The status
is taken as this app answers it, so after a restart a recurring chat blocked on
a permission request reads `idle` until its transcript is read.

It also keeps its own footprint down. Folding the agent stream is a continuous
churn of short-lived allocations, and glibc keeps the freed pages in the
per-thread arena they came from, so a long-lived chat app's RSS tracks the
high-water mark of every arena at once rather than what it holds. The program's
supervisord entry caps the arena count with `MALLOC_ARENA_MAX` so that
high-water mark is summed over fewer arenas.
