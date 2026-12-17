# notification-sender

The one sender of the workspace's notifications. Every notification a workspace sends to its
owner (an agent's message from the notify skill or the chat app, a routine's or the Caretaker's
notice, the resource gauge's warning, a filed permission request) goes through this library, so
each gets an id, reaches the desktop as it did before, and is also stored in the account's
inbox on the connector, so it is no longer lost while every client is away.

It is **stdlib-only**: the notify skill runs it under a bare `python3` with no venv, through a
`sys.path` entry for `src/`. It must not depend on any third-party package, which is also why
it spells the latchkey gateway's environment and header names itself rather than importing
`latchkey_access`.

## Callers

- The notify skill (`.agents/skills/notify-user/python/notify_user_skill/notify_user.py`),
  which puts `src/` on `sys.path` when run by its path; its exit code is `is_sent`.
- The chat app (`system/apps/chat/imbue/chat/imbue_studio_notifications.py`): mentions and
  sign-in notices, chat reads when a page starts watching a chat, and the permission requests
  it reads being filed and settled.
- The routines library (`system/libs/routines/src/routines/notifications.py`), for a routine's
  notice, and through it the Caretaker's question (`system/services/caretaker/src/caretaker/announce.py`).
- The shell's resource gauge
  (`system/apps/system_interface/imbue/system_interface/shell/resource_gauge.py`), which resends
  an undelivered warning under the id it first used.
- The `notification-outbox` service (`system/services/notification_outbox`), which sends
  nothing through it but takes the outbox's routes, answers, id rule and paths from here.

The notify skill, the routines library and the resource gauge count a notification delivered
only when `SendResult.is_sent` is true (the gauge tries again until it is); the chat app's sends
are best-effort and only logged.

## Sending

- `new_agent_message(chat_id=..., title=..., message=..., destination=..., watched_by=...)`
  makes a `Notification` sent now, under a fresh id (`new_message_id()`: `msg-` and 32
  lowercase hex characters, the format the desktop mints its own in), or under the id its
  sender gives when it resends one it sent before. An empty or whitespace-only message, or an
  id the connector would refuse, raises `InvalidNotificationError`.
- `send_notification(notification, desktop=..., outbox=..., http=...)` posts the notification to
  the desktop's per-agent notifications route through the gateway's `minds-api-proxy` and, on
  a second thread at the same time, hands its inbox copy to the outbox. Its `SendResult` counts
  it sent (`is_sent`) when the desktop answered 200 (`is_desktop_accepted`) or the outbox says
  the connector took it (`InboxOutcome.ACCEPTED`); a copy only queued for later does not count.
  It keeps what each side answered: `desktop` is a `DesktopAnswer` (the HTTP status, or None when
  the desktop could not be reached, and the first 200 characters of its answer or the reason it
  could not be reached), or None with no route to the desktop, and `inbox` is the copy's
  outcome. The library logs neither; each caller logs a desktop that refused or could not be
  reached, even when the inbox took the copy.
- `DesktopRoute.from_environ(environ, agent_id)` reads the gateway's address, password and
  permissions override from the environment mngr injects; it is None without the address, the
  password or an agent to send as, and then only the inbox is told.
- `file_permission_request(notification, outbox=...)` hands a filed permission request to the
  inbox only, under the request's own id; the desktop has it from the gateway already. A
  request id that breaks the id rule gets no inbox entry, with a warning on stderr.
- `report_chat_read(chat_id, looked_at, ...)` tells the desktop that the chat was read and the
  inbox when it was looked at, and answers a `SendResult`;
  `report_permission_requests_settled(ids, outbox=...)` tells the inbox which requests were
  settled and answers its `InboxOutcome`, and sends nothing, answering None, for none. An id that breaks the id rule
  is dropped from the report with a warning, since the service would refuse the whole batch
  for it.

What the desktop gets is unchanged, plus `notification_id`. The inbox copy follows the
connector's contract (its README, "Notification inbox"), fitted to its limits in `limits.py`: a
title over 200 characters or a message over 2000 is cut to its first 199 or 1999 plus `…`; a
destination over the limits is sent as null rather than cut; a chat id that breaks the id rule
is sent as `""`. `is_watched` is true when the sender named any watcher.

## The outbox

The inbox copy goes to the `notification-outbox` service, the only notification sender that
reads the relay token (agents' scripts never do): `SocketOutboxClient` POSTs it as JSON over HTTP on the Unix socket
`/tmp/imbue-notification-outbox.sock` (`OutboxRoute`: `/notifications`, `/chat-reads`,
`/permission-requests/settled`) and waits up to 8 seconds for `{"inbox": "accepted" | "queued" |
"not_sent"}`. A 400 means the service refused the body, which is then not sent. When the socket
is missing, does not answer in time, or answers anything else, the request is written to the
drop box, `data/system/notification_outbox/incoming/` under the workspace root, as
`{"route": ..., "body": ...}` in a file named `<UTC nanoseconds, 20 digits>-<uuid4 hex>.json`,
so the files sort in the order they were written; it is written under another name and renamed
when complete. When even that fails, the request is not sent and a warning on stderr names the
route and the reason, never the notification's text.

## Tests

`testing.py` holds `RecordingOutboxClient` (answers a chosen outcome and records each
hand-off), `RecordingHttpClient` (answers chosen statuses and records each request) and
`stub_outbox_service`, a stand-in for the service on a Unix socket.
