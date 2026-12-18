# inbox (the app)

The inbox app keeps the workspace's notifications as data under `data/.apps/inbox/`, so that a
notification sent while nobody is looking waits, and one viewed on any device clears on all of
them. It has no window, runs whenever the workspace does, and is never stopped by the shell.
The design is `specs/notification-inbox/spec.md` in the mngr repository.

Who calls it:

- **Senders**, programs inside the workspace, find it with `resolve_app_url("inbox")`
  (`imbue.app_sdk.apps`) and call it directly. They add a notification, report that the owner
  looked at a chat, and report a notification viewed inside the workspace.
- **The owner's clients** (the Imbue Studio desktop app and the web) call the shell's workspace
  route `/api/workspace/notifications/<version>/<operation>`, which passes the call on to
  `/api/notifications/<version>/<operation>` here, with its query, body and identity header. They
  list what changed, dismiss by id, and dismiss everything they listed.

## The contract, version 1

Everything a sender or a client relies on is below, and `contract/v1/cases.json` holds it as
cases that `test_inbox_contract.py` replays. Every replayer sends every call of each sequence, in
order, to its own fake or real inbox, and only its own side goes through its own code: the
sender's calls through a sender, the owner's through a client's path to the shell's route. An
answer is matched by the members a case names, so a member the app later gains never fails a
case. What the app does behind the routes is the
workspace's own to change: retention, filtering, where else a notification goes. The routes'
paths, members and answers are not: a change a client of `v1` would misread takes a new
version, served beside `v1`. A version may gain optional members.

### Values

| Value | Rule |
| --- | --- |
| Notification id | 1 to 128 characters from `A-Za-z0-9._:-`, the first a letter or digit. Unique within the workspace. |
| Chat id | Empty, or the notification id's rule. |
| Title | 0 to 200 characters. |
| Message | 1 to 2,000 characters. |
| Destination | `null`, or at most 10 string members, each key 1 to 100 characters and each value up to 1,000. |
| Characters | Counted as code points. A NUL or a lone surrogate in a title, message or destination becomes U+FFFD; in an id it is refused. |
| A time sent | RFC 3339 with an offset. A time later than the app's clock counts as the app's clock. |
| A time answered | RFC 3339 in UTC with microseconds: `2026-12-17T10:00:00.123456Z`. |
| A cursor | Opaque. `""` means "from the start". Send back the last `next_cursor` you were given. |
| Members a route does not know | Ignored. |
| A body | One JSON object of at most 256 KiB. |
| A refusal | `{"detail", "code"}` under its status. The one exception is the app SDK's request guard, which answers a malformed identity header with 400 and a caller it does not admit at all with 403, with no `code`; a caller that follows this contract never meets either. |
| A title, message or destination | Untrusted text: any program inside the workspace, a visiting agent's included, can write one. A client shows a title and a message as plain text, never as markup, and acts only on destination keys and values it recognises. |

### Sender routes (inside the workspace only)

A request that carries an `X-Imbue-Identity` header came through a proxy and is refused with
403 `IN_WORKSPACE_ONLY`.

- `POST /api/notifications/v1/entries` takes `{notification_id, chat_id, title, message,
  destination, sent_at, is_watched}` and answers `{is_new, is_viewed}`. A repeated id changes
  nothing and answers `is_new: false`. An entry is stored already viewed when `is_watched` is
  true, when the owner dismissed its id earlier, when the workspace reported it viewed earlier,
  or when a chat read of its chat at or after its `sent_at` is held.
- `POST /api/notifications/v1/chat-reads` takes `{chat_id, looked_at}` (a chat id that is not
  empty) and answers `{viewed_count}`. It views the chat's notifications sent at or before
  `looked_at`, and keeps the latest look so that one arriving later is stored viewed.
- `POST /api/notifications/v1/views` takes `{notification_id}` and answers `{viewed_count}`. An
  id not yet held is remembered.

What a sender does with each answer:

| Answer | Meaning | The sender |
| --- | --- | --- |
| 200 | Done, or already done | Deletes it from its outbox |
| 400 `INVALID_REQUEST`, 413 `TOO_LARGE`, 422 `OVER_LIMIT` | Malformed, too large, or over a size | Deletes it and logs its id: refused for good |
| 429 `CAP_REACHED`, with `limit` | Adds only: the daily cap is reached | Holds its pending adds 15 minutes |
| 404 | No inbox of this version | Keeps desktop-only delivery |
| `AppNotRegisteredError` | No app named `inbox` | Keeps desktop-only delivery |
| 500 `STORAGE_FAILED` | A file could not be written; what was written stands | Retries: the call is idempotent |
| Other 5xx, a refused connection, a timeout, `ShellUnreachableError` | The app or the shell is down | Retries |

### Owner routes

They answer a request whose identity header vouches for the workspace's owner, or one with no
header (a caller inside the workspace), and refuse anyone else with 403 `OWNER_ONLY`.

- `GET /api/notifications/v1/entries?after=<cursor>&limit=<1-200>` changes nothing and answers
  `{entries, dismissals, removals, next_cursor, has_more, is_reset}`. `after` defaults to `""`
  and `limit` to 200. It lists each id changed after the cursor once, as it now stands, oldest
  change first, at most `limit` ids across the three lists; `has_more` says that another call
  with `next_cursor` would list more:
  - `entries`: notifications, each `{notification_id, chat_id, title, message, destination,
    sent_at, stored_at, viewed_at}`;
  - `dismissals`: ids the owner dismissed that no notification holds, each
    `{notification_id, dismissed_at}`. A pending permission request's id is one: this app
    records only whether a request was dismissed, and its details are the machine's;
  - `removals`: ids whose notification or dismissal this app deleted. Forget what you hold
    under each.
  - `is_reset: true` means the answer lists from the start although you named a cursor: drop
    what you hold from this workspace's inbox and keep what this listing and its next pages
    answer. It happens when the cursor is of another inbox (one made again), is ahead of this
    inbox (a workspace restored from a backup, while your cursor is still above its counter), or
    is older than a removal this app no longer keeps (removal records are kept 7 days).
- `POST /api/notifications/v1/dismiss` takes `{notification_ids}` (1 to 200) and answers
  `{viewed_count, dismissed_count}`. An id no notification holds is remembered and listed as a
  dismissal.
- `POST /api/notifications/v1/dismiss-all` takes `{listed_through}`, the `next_cursor` of your
  last listing, and answers `{viewed_count, is_reset}`. It views what arrived by then and
  nothing that arrived later. A cursor of another inbox, or one ahead of this inbox, views
  nothing and answers `is_reset: true`.

The owner routes refuse with 400 `INVALID_REQUEST` (a malformed body, cursor or `limit`, no ids
or more than 200), 403 `OWNER_ONLY`, 404 `NOT_FOUND` (a version, an operation or a method this
app does not serve under `/api/notifications/`), 413 `TOO_LARGE` and 500 `STORAGE_FAILED`.

A client shows a notification while it is unviewed, and a pending permission request unless its
id is among the dismissals or is a viewed notification. Through the shell, this app's 404 and a
missing app are answered 409 `NO_INBOX`, an app that does not answer is 503
`INBOX_UNAVAILABLE`, and a preview shell refuses with 403 `PREVIEW`. A client reads `NO_INBOX`
and `INBOX_UNAVAILABLE` as no inbox for that poll. A wrong method is answered as an unserved
operation, so a client that sends one sees `NO_INBOX`.

## What the shipped app keeps

| Setting in `data/.apps/inbox/settings.toml` | Default | What it is |
| --- | --- | --- |
| `viewed_retention_days` | 7 | A viewed notification is removed this long after it was viewed |
| `unviewed_retention_days` | 30 | An unviewed one is removed this long after it was stored |
| `early_report_retention_days` | 30 | A chat read, a view of an id not held and a dismissal are kept this long after they were last reported |
| `daily_add_cap` | 500 | New notifications in any 24 hours |
| `chat_reads_kept` | 1000 | Chats whose latest read is kept |
| `early_reports_kept` | 5000 | Remembered views and dismissals kept |

The file is optional and read when it changes. A value missing, of the wrong type or out of
range falls back to its default, and the log says which. The sizes and the 200 per listing or
dismissal are the contract's, not settings.

The data itself:

- `entries/<sha256 of the id>.json`: one notification each.
- `state.json`: the change counter, chat reads, remembered views and dismissals, removal
  records (kept 7 days), and the adds of the last 24 hours.

Every write goes to a temporary file that replaces the old one, and the app rebuilds its counter
from both after a crash, so no change number is given twice. A dismiss-all or a chat read over
many notifications commits them in chunks of at most 200, so a listing made meanwhile may see
part of it done; sending it again finishes it. A sweep runs at start and hourly,
once the app holds its port; `/api/health` answers `sweeper_alive`, and the log says so at error
level if the sweep stops.
The log holds ids, kinds and outcomes, never a title, a message or a destination.

## If you change this app

Run `uv run --no-sync pytest system/apps/inbox` after any change. A failing case of
`test_inbox_contract.py` means the change breaks the contract: the sender then keeps
desktop-only delivery and every client treats this workspace's inbox as missing. A change to
what a route means takes a new version beside `v1`, with its own cases.

Retention and the caps are settings: change `settings.toml`, not the code. A defect in the
shipped app is reported upstream rather than fixed here (the workspace's `AGENTS.md`, "Updates").
