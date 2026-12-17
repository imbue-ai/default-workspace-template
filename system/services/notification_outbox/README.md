# notification-outbox

The supervised program that holds the workspace's notification outbox and
delivers each entry to the owner's inbox on the connector with the share's
relay token, so a notification sent while every client is away waits there.
Every sender in the workspace (the notify skill, the chat app, the routines and
the Caretaker, the resource gauge) reaches it through the
`notification_sender` library, which also posts each notification to the
desktop as before; this service only handles the inbox copy.

**The connector must be deployed first.** Its notification inbox routes (on
Imbue's hosted connector, which is not part of this repository or of public
mngr) have to be live before a template release that runs this service. Against a connector without them every
request answers 404, which is retried until the entry is given up 72 hours
after it was made.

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

## What it reads

The relay token and the connector's address come from `data/.secrets/share.env`
(`SHARE_RELAY_TOKEN` and `SHARE_CONNECTOR_URL`, read with
`share_gateway.materials`), which the desktop or the connector writes when web
access is turned on and removes when it is turned off. This service is the only
notification sender that reads the token; the senders that hand it requests,
agents' scripts among them, never open the file. It is read again on every
request and every pass:

- **Missing**: web access is off. A request is answered `not_sent` and nothing
  is queued, every drop box file is deleted unread, and every waiting entry is
  deleted at the next pass without a request. A workspace without web access
  keeps desktop-only delivery, and turning web access on later uploads nothing
  sent before.
- **Present but unreadable or unparsable**: taken as passing. Requests are
  queued unsent, and each due entry counts a failed attempt and is kept.
- **Changed** (a re-share, by the materials' digest): every entry is due at
  once, so a new token delivers without waiting out a long gap. The 429 hold
  stays, since the limit is the workspace's.

## The outbox

Under `data/system/notification_outbox/`, not `data/.state/`, since neither the undelivered
sends nor the ledger can be rebuilt:

- `pending/<entry id>.json`: one file per entry, written only by this service.
  An add is filed under its notification id, a chat read under an id of its
  own, a view under `viewed-` plus the request's id.
- `incoming/`: the drop box (below).
- `permission_requests.json`: the ledger of permission requests the outbox
  queued or delivered, each kept 30 days (the inbox's unviewed retention), and
  at most 5000, the oldest dropped with a warning.

An entry is one of three requests to the connector:

- **An add** (`POST /workspace-notifications`, the body the sender made). One
  whose id is already pending sends nothing and answers `queued`; a permission
  request in the ledger and no longer pending was already queued or delivered
  (and may since have been given up or refused), so it sends nothing and
  answers `accepted`.
- **A chat read** (`POST /workspace-notifications/chat-read`). When several are
  pending for one chat, one request carries the latest `looked_at` and a 200
  deletes them all.
- **A view** (`POST /workspace-notifications/<id>/viewed`), made by a settled
  report for each request id in the ledger; an id not in it is dropped without
  a request, since the connector never had it from here. This lets the chat
  app report every resolution it reads, its backlog on start included.

## The socket and the drop box

A sender POSTs JSON over HTTP on the Unix socket
`/tmp/imbue-notification-outbox.sock`, to `/notifications`, `/chat-reads` or
`/permission-requests/settled`. The service ingests the drop box first, so a
report is never judged before a request written there earlier, queues the
request and makes one attempt to send it at once, then answers
`{"inbox": ...}`:

- `accepted`: the connector answered 200 during the call, or the permission
  request was already queued or delivered before;
- `queued`: the outbox holds it and retries;
- `not_sent`: nothing holds it (web access is off, it was made 72 hours ago,
  the connector refused it, or it could not be written and its one attempt
  failed).

A body that is not a JSON object, or whose ids or times break the connector's
rules, answers 400, an unknown route 404, and any other failure 500. A body
over 1 MiB is refused, and a sender that sends nothing for 10 seconds is let go.

When the socket is missing, does not answer within the sender's 8 seconds, or
answers anything but 200 or 400, the sender writes the request to the drop box,
`data/system/notification_outbox/incoming/`, as `{"route": ..., "body": ...}` in
a file named `<UTC nanoseconds, 20 digits>-<uuid4 hex>.json`, written under
another name and renamed when complete. The service reads the drop box in name
order (the order the files were written) at start, on every pass and before
every socket request, without sending. A file is deleted once its request is
held in `pending/`, dropped (a request it would refuse, with a warning; one made
72 hours ago), or answered: one whose entry cannot be written, as on a full
disk, keeps its file and gets attempts on the entry's schedule until the
connector takes or refuses it.

## Answers and retries

What each answer from the connector does (its README's rule for senders):

- **200**: the entry is deleted. A permission request stays in the ledger; a
  view's request leaves it.
- **400, 413, 422**: the entry can never be accepted, so it is deleted, logged
  with its id and the status.
- **429**: the entry is kept, and every pending add is held for 15 minutes,
  since the limit is the workspace's, not the entry's. Chat reads and views are
  not held.
- **Anything else** (a 401 while the share is off, which a new token may end; a
  404 from a connector without the routes; a 5xx; a failed request): the entry
  is kept and retried.
- **No answer** (5 seconds without one, or a refused connection): the connector
  is unreachable. The pass ends there, and every entry waits on one
  drainer-wide schedule, so a pass after a restart with many due entries costs
  one timeout, not one per entry.

After a failure an entry (or, when the connector is unreachable, the whole
outbox) waits 15 s, 30 s, 1 min, 2 min, 5 min, then 15 min between attempts.
The schedule is kept in memory, so after a restart every entry is due at once.

Each pass ingests the drop box, deletes unsent every entry 72 hours past when
its sender made it (an add's `sent_at`, a chat read's `looked_at`, a settled
report's `reported_at`; never when the service ingested it) and then the oldest
beyond 2000 pending entries, logged by id, prunes the ledger, and sends each due
entry, oldest first. The 72 hours keep any resend well inside the 7 days the
connector keeps a first copy and recognises a replay. The connector accepts 500
new notifications a day per workspace, so 72 hours is at most 1500 adds; a
backlog beyond the cap could not all be delivered anyway.

## Logging

The program logs to `/var/log/supervisor/notification_outbox-stderr.log`: ids,
kinds, routes and statuses only. A notification's title, message and
destination and the relay token are never logged, and tracebacks are written
without variable values for the same reason. An unreadable `share.env` is
reported without the parser's error, which would quote the file.

## Tests

`testing.py` holds `FakeConnector` (answers chosen statuses per path, records
each request, and can hold one open), `FakeClock`, `post_to_outbox_socket` (a
raw client for the socket), `drop_box_writer_for` (the library's client with no
service, so it writes the drop box) and helpers that write a `share.env`.
