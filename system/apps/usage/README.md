# Usage

Where the workspace's AI use goes: plan limits over time, tokens per day, and which chats, helpers, routines and apps used them.

It counts what the chat's own usage meter counts, by the same rules, across every agent and every call from code; `system/testdata/usage_counting` holds the fixture both are checked against.

## Sources

One process serves the page and runs an ingest thread every 10 s (`ingest.py`). The ingest's connection is the store's only writer and the only code that creates its schema, which it does at start-up before the page is served; each page request opens the store read-only, so it never waits on the ingest's write transaction.

| Source | Reader | Key |
| --- | --- | --- |
| Each agent's `events/<harness>/common_transcript/events.jsonl`, live (`~/.mngr/agents/<id>/`) and removed (`~/.mngr/preserved/<name>--<id>/`) | `agents.py` | `(agent_id, extra.message_id or event_id)`; a later step of a response replaces what an earlier one said |
| A Claude chat's helper (sub-agent) session files, `<account>/projects/<work dir>/<session id>/subagents/*.jsonl`, which the transcript leaves out | `helpers.py` | `(agent_id, message.id)`, the later line winning |
| Agent labels: `data.json` (re-read when its mtime changes), `manifest.json` for removed agents | `agents.py` | `agent_id` |
| `ai_integration`'s call log, `data/.state/ai_calls/<UTC day>.jsonl` | `calls.py` | `call_id` |
| Each live agent's `usage_state.json` (plan limits) at its root, else (Codex) at `plugin/codex/home/`, sampled when its mtime changes and dated by its `observed_at` (else its mtime) | `limits.py` | a reading per account and limit, stored when it changed |
| The chat app's saved list prices, `data/.apps/chat/model_prices.json` (LiteLLM's table), read again when its mtime changes | `prices.py` | model id |

Files are read incrementally by `(path, inode, byte offset)` cursors (`tail.py`): only whole lines, from the stored offset; a replaced or truncated file is read again, which the unique keys make harmless. A line longer than one 8 MB read is passed over and counted as skipped.
A live agent's files are listed again once a minute. A removed agent's folder is listed afresh on every tick until it is finished: once its `manifest.json` is written and no live folder with its id is left, a tick that reads all of it without an error and finds nothing new finishes it. A finished folder is left alone, except that every five minutes its transcripts' sizes and mtimes are compared with those it was finished with, and it is read again if they changed.
A value that is not finite or is out of range (a NaN, a count past 2^53, a time a date cannot hold) is read as missing, and a line that still fails to parse is skipped and counted. A file, an agent's folder or a usage file that fails to read stops only itself: it is logged once while it lasts and read again next tick.
If a tick or the store's opening fails in a way it does not expect, the ingest thread logs it with its traceback and tries again after a wait that doubles from one tick up to five minutes; the page and `/health` show "Ingest stopped: <reason>" until a tick succeeds, so a failure that repeats never takes the page down.
`agents.py` is the only code that knows mngr's on-disk layout, and `parse_usage_state` in `limits.py` the only code that knows `usage_state.json`'s.

## Store

`data/.apps/usage/usage.db` (SQLite, WAL); the schema and its ordered migrations are in `store.py`, and the store's `user_version` says how many it has had. The ingest applies the missing ones when it opens the store; a store from a newer version of the app (after a downgrade) is not opened, and the page says so while the ingest retries.
Token columns are `input_uncached, cache_read, cache_write, output`, NULL when not reported.
Plan use has no cost; pay-per-use rows keep the reported cost or NULL. The page prices a NULL-cost row at query time from the list prices (its tokens summed per model, so a newer table re-prices history) and marks any total that includes such an estimate; a row with no tokens or an unlisted model stays "cost unknown".
After 90 days a row drops its copy of the raw record and keeps its pointer to the source. The call log's writer (`ai_integration`) deletes its own day files after 400 days; the ingest only forgets the cursors of the files that are gone.

## Code

`data_types.py` holds the kinds (`AgentKind`, `EntityGroup`, `OpenTargetType`, `Billing`, `UsageSource`) and the account and price models, and money is a `Decimal` throughout; `interfaces.py` holds what the queries read from outside the store (the price table and the workspace's accounts, apps and links). `runner.py`'s `create_app` builds the web app over a store path and a workspace, so tests make one over fixtures.
The page loads the page kit's stylesheet and script (`/_static/workspace_theme.css` and `.js`) and reads every colour from the design system's tokens.

## API

`/api/summary` (the whole page for a range), `/api/entity` (one row's drawer: what opens it, its agents and calls, its raw records). `/api/schema` describes them.
No route serves what an agent was told or said: the app can be shared on its own, and a conversation is read in the chat app. A row links to its chat, and a helper's drawer to the chat that started it.
A stored row keeps only the fields of its source record the readers know (a step's known `extra` and `metrics` keys, a call-log line's fields), never an open-ended dict. A share guest, told apart by the share gateway's `X-Imbue-Identity` header (`owner` false, or a header that does not parse), gets a row's drawer without its raw records, and a script's calls by the script's file name; a script's row key is a digest of its path, so no page names a local path. Chat, agent and routine names are shown to a guest as to the owner.
