# notification-outbox

The supervised program that holds the workspace's notification outbox and
delivers each entry to the workspace's own inbox app (`system/apps/inbox`), so a
notification sent while every client is away waits there. Every sender in the
workspace (the notify skill, the chat app, the routines and the Caretaker, the
resource gauge) reaches it through the `notification_sender` library, which also
posts each notification to the desktop; this service only handles the
inbox copy.

The inbox app needs no credential and the notification text stays inside the
workspace. A workspace whose template predates the inbox app has no inbox, and
keeps desktop-only delivery until it is updated.

## How it runs

The supervisord program `notification_outbox`
(`system/supervisord.conf.d/notification_outbox.conf`) runs the console script
`notification-outbox` (`notification_outbox.runner`) from the workspace root,
which every path below is relative to. At start it ingests the drop box, then
serves its socket on a thread (replacing a socket file a killed run left
behind) and drains the outbox every 5 seconds on its main thread until
supervisord stops it. A failure in one pass is logged and the next pass takes
the outbox up again, since everything is on disk. The System Monitor lists it
as "Notifications"; its OOM band is 53, and a shed loses nothing.

## Finding and calling the inbox app

Each attempt finds the app again with `resolve_app_url("inbox")`, never keeping
its address, since a user's change may move it. That is one read of the shell's
inventory on loopback per attempt. The service then posts JSON to
`<url>/api/notifications/v1/entries` or `/chat-reads`, with no
`X-Imbue-Identity` header, which is how the app knows the call is a sender's.
Its HTTP client ignores proxy variables in the environment: the app is on
loopback, and a call that went through a proxy would arrive looking like one
from outside the workspace, which the app refuses.

What an answer means for the entry that carried the request (the inbox app's
README, "What a sender does with each answer"):

| Answer | The service |
| --- | --- |
| 200 | Accepted: the entry is deleted. |
| 400, 413, 422 | Refused: the entry can never be accepted, so it is deleted, logged with its id and the status. |
| 429 on an add | The workspace's cap of 500 entries in 24 hours: the entry is kept, and every pending add is held for 15 minutes. Chat reads are not held. |
| 404 with any code, 403 `IN_WORKSPACE_ONLY`, or no app named `inbox` in the inventory (once the boot grace below is over) | No inbox: the entry is deleted and the send answers `not_sent`, so the workspace keeps desktop-only delivery. An entry that was waiting in the outbox, or a drop box request that could not be written, is logged at info with its id and the reason; a send answered `not_sent` is logged only at debug, so a workspace without the app does not log a line per send. A 403 is also logged as a warning, since it means the call went through a proxy, which is a fault. |
| The shell cannot be reached, a refused or reset connection, a connection dropped mid-answer, a timeout, or any 5xx (a `STORAGE_FAILED` 500 among them) | Unreachable: the pass ends and the whole outbox waits on one schedule, so a failing app gets one request per pass, not one per entry. A 5xx is logged with its status, and the entry that got it also waits its own schedule, counted from the end of the outbox's wait, so the next pass sends the entries behind it first. |
| Any other status (a 403 with a code other than `IN_WORKSPACE_ONLY` or none, or a 429 on a chat read, which the contract says never happens), or a request that fails with no status, such as an app URL that cannot be used | Retry: the entry alone waits on its own schedule, logged with the status. It holds no adds. |

**Boot grace.** The inbox app is listed in the inventory only once its own
program has started, which on a new workspace's first boot or just after a
template update can be well after this service starts. For the first 5 minutes
after the service starts, a missing app counts as unreachable, so a send that
arrives before the app has registered is queued and retried. After that a
missing app is no inbox.

**Time budget.** The sender waits 8 seconds for the service's answer. Finding
the app can take 5 of them (the shell client's fixed timeout), so the attempt at
ingest has a 6 second deadline counted from when the socket request arrived:
the post waits that deadline less the time already spent, and at least 1
second, which leaves 2 seconds of the library's 8 second wait for the answer to
reach it. Without this deadline a slow attempt would make the sender fall back
to the drop box and report "queued" for a copy the app took, which would be
harmless (a repeated id answers `is_new: false`) but misleading. That attempt is
the only one an ingest makes: it admits what waits in the drop box without
attempting any of it, and leaves those attempts to the drain pass. An attempt
made by a drain pass keeps a 5 second post timeout.

After a failure an entry (or, when the app is unreachable, the whole outbox)
waits 15 s, 30 s, 1 min, 2 min, 5 min, then 15 min between attempts. After a
5xx both wait: the outbox on its schedule, and then the entry that got the 5xx
for its own next wait, so an entry the app always fails on cannot keep the
entries behind it from being sent. The schedule is kept in memory, so after a
restart every entry is due at once.

## The outbox

Under `data/system/notification_outbox/`, not `data/.state/`, since the
undelivered sends cannot be rebuilt from anything:

- `pending/<entry id>.json`: one file per entry, written only by this service.
  An add is filed under its notification id, a chat read under `read-` and an
  id of its own.
- `incoming/`: the drop box (below).

An entry is one of two requests to the inbox app:

- **An add** (`POST .../v1/entries`). The service reads the notification's id
  and `sent_at` and posts only the contract's seven members
  (`notification_id`, `chat_id`, `title`, `message`, `destination`, `sent_at`,
  `is_watched`), whatever reached the socket or the drop box, so a script that
  writes the socket directly cannot send more. One whose id is already pending
  sends nothing and answers `queued`.
- **A chat read** (`POST .../v1/chat-reads`), posted with its `chat_id` and
  `looked_at` only, as an add is with its seven members. When several are
  pending for one chat, one request carries the latest `looked_at` and a 200
  deletes them all.

There is no entry for a permission request: those stay the pending requests
both clients already read, and the inbox app holds agent messages only. Nothing
reports a view either, since no sender in the workspace has one to report.

## The socket and the drop box

A sender POSTs JSON over HTTP on the Unix socket
`/tmp/imbue-notification-outbox.sock`, to `/notifications` or `/chat-reads`.
The service admits the drop box first, so a request is never judged before one
written there earlier, queues the request and makes one attempt to send it at
once, then answers `{"inbox": ...}`:

- `accepted`: the inbox app answered 200 during the call;
- `queued`: the outbox holds it and retries;
- `not_sent`: nothing holds it (the workspace has no inbox, it was made 72
  hours ago, the app refused it, or it could not be written and its one attempt
  was not taken).

A body that is not a JSON object, whose ids or times break the inbox's rules,
or that holds a number JSON cannot carry (`NaN` or an infinity) anywhere,
answers 400, an unknown route 404, and any other failure 500. A body over 1 MiB
is refused, and a sender that sends nothing for 10 seconds is let go. A lone
surrogate in the body's text (argv holding bytes that are not UTF-8 gives one)
can be neither stored nor posted, so the service replaces each with U+FFFD, as
the inbox app does; an id that holds one breaks the id rule and is refused. If a
body that cannot be encoded reaches the inbox client anyway, its post answers as
a refusal and the entry is deleted.

When the socket is missing, does not answer within the sender's 8 seconds, or
answers anything but 200 or 400, the sender writes the request to the drop box,
`data/system/notification_outbox/incoming/`, as `{"route": ..., "body": ...}` in
a file named `<UTC nanoseconds, 20 digits>-<uuid4 hex>.json`, written under
another name and renamed when complete. The service reads the drop box in name
order (the order the files were written) at start, on every pass and before
every socket request, without sending. A file is deleted once its request is
held in `pending/`, dropped (a request it would refuse, with a warning; one made
72 hours ago), or answered: one whose entry cannot be written, as on a full
disk, keeps its file and gets attempts on the entry's schedule, made at start
and by the drain pass, never by a socket request, until the app takes or
refuses it, or the workspace turns out to have no inbox.

A queued entry that meets "no inbox" at a later attempt is deleted too, so
a send that was queued during the boot grace is dropped if the app never
appears.

## Bounds

Each pass ingests the drop box, deletes unsent every entry 72 hours past when
its sender made it (an add's `sent_at`, a chat read's `looked_at`; never when
the service ingested it) and then the oldest beyond 2000 pending entries,
logged by id, and sends each due entry, oldest first. The inbox app takes at
most 500 new entries a day per workspace, so 72 hours is at most 1500 adds; a
backlog beyond that could not all be delivered anyway.

An id is at most 128 characters, a title 200 and a message 2,000; a
destination holds at most 10 entries, each key at most 100 characters and each
value 1,000. The sender trims a title and a message to these, sends a destination
over its limits as none and refuses an id that breaks the rule, and an
entry the app rejects as malformed or too large is deleted, not retried.

## Logging

The program logs to `/var/log/supervisor/notification_outbox-stderr.log`: ids,
kinds, routes and statuses only. A notification's title, message and
destination are never logged, and tracebacks are written without variable
values for the same reason.

## Tests

`testing.py` holds `FakeInbox` (answers a chosen status per operation, records
each request, and can hold one open), `FakeClock`, `StandInResolver` (stands in
for `resolve_app_url`), `loopback_inbox` and `loopback_shell` (a stand-in app
and a stand-in shell inventory on loopback ports, for the tests that find the
app as the service does), `post_to_outbox_socket` (a raw client for the socket),
`drop_box_writer_for` (the library's client with no service, so it writes the
drop box), and the real inbox app served in process through
`httpx.WSGITransport`, so the outbox's tests can post to the app itself and
replay the app's shared contract cases.
