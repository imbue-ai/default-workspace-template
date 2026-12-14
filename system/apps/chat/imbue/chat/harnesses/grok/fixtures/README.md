# Grok common transcripts recorded on a stub model

Each `.jsonl` file but the `_refusals.jsonl` ones is the `events/grok/common_transcript/events.jsonl` that mngr's
grok plugin wrote for one agent, which is the file `harnesses/grok/watcher.py` reads. They were recorded on
2026-12-08 from Grok Build 2.0.13 running against the stub model server in mngr's `imbue/mngr_grok/testing.py`,
with mngr at the commit that writes a grok prompt as it is submitted and a `Task` call as its subagent starts
(imbue-ai/mngr-internal#3785, 38e67a5ab3). No real account ran a turn, and every prompt is a stub trigger word with a
few neutral words after it.

| File | What the agent was sent |
| --- | --- |
| `shell_call.jsonl` | `TOOLTEST`: one `Shell` call that exits 0 |
| `failed_call.jsonl` | `BADCALL`: a `Shell` call with no command, which grok cannot run; then a `Shell` command that exits 3 |
| `slow_tool_running.jsonl` | `SLOWTOOL`, copied while its 8 s `Shell` call ran: the call with no result |
| `slow_tool.jsonl` | the same agent once that turn ended |
| `narrated_tool.jsonl` | `SLOWTOOL NARRATETEST`: the message that calls the tool also has text, which grok writes as the tool ends |
| `cancelled_tool.jsonl` | `SLOWTOOL`, then Ctrl+C once the `Shell` call was in the transcript; then a plain prompt |
| `foreground_subagent_running.jsonl` | `SUBAGENTFG` to a stub whose subagent replies over 15 s, copied while the subagent ran: the `Task` call with no result |
| `foreground_subagent.jsonl` | the same agent once that turn ended |
| `background_subagent.jsonl` | `SUBAGENTBG`: a `Task` call in the background, then the turn grok starts itself when the subagent ends |
| `queued_message.jsonl` | `SLOWTEST`, and a second message sent while that turn ran |
| `compact.jsonl` | a plain prompt, `/compact`, a plain prompt |
| `failed_turn.jsonl` | `FAILTEST`: the model request answers HTTP 400; then a plain prompt |
| `auth_failed_turn.jsonl` | the model request answers HTTP 401 |
| `guard_refused_call.jsonl` | `SLOWTOOL` to an agent whose work dir's `.grok/hooks/policy.json` runs this repo's `system/scripts/workspace_bare_scripts/agent_grok_policy_guards.py` before each call: the foreground-sleep guard refuses the call |
| `guard_refused_call_refusals.jsonl` | the `grok_policy_refusals.jsonl` that dispatcher wrote in that agent's state dir |
| `guard_refused_secret_read.jsonl` | a `Shell` call of `cat data/.secrets/proof.env` to an agent with the same hook: the secrets guard refuses it |
| `guard_refused_secret_read_refusals.jsonl` | the `grok_policy_refusals.jsonl` of that agent |
| `denied_read.jsonl` | `READTEST` to an agent with the permission rule `deny = ["Read(read_target.txt)"]` |

The stub has no trigger for a failing command, a rejected credential or a secret file read, so the recording run
added one of each to it: a `Shell` call of `echo failing-output; exit 3`, an HTTP 401 answer with an
`authentication_error` body, and the `Shell` call of `cat data/.secrets/proof.env`.

The files are as mngr wrote them, except that every path on the recording machine was replaced with one under
`/scratch/`.

## Sign-in screens

`sign_in_screens.json` holds what `grok login` printed on Grok Build 2.0.13, run in a container from the workspace
image with a scratch home and no browser, and stopped before any sign-in was approved: `login` with
`GROK_SIGN_IN_CHOOSER=false` (`grok login --device-auth` printed the same page), and `login_server_unreachable` with
the container's network off. The page's `challenge` and `uuid` are placeholders. With the menu not pinned off, grok
first asked "Choose a sign-in method" (Cursor or Grok), and both rows led to a cursor.com page. Left alone, grok was
still waiting on the page after 1000 seconds. No finished sign-in is recorded: that needs a page approved in a
browser.

## Model list

`models_cache.json` is the `agent-host/models_cache.json` Grok Build 2.0.13 wrote in an mngr agent's grok home on
2026-12-09, signed in through Cursor's sign-in page; `grok models` wrote the same list in a home of its own. It is cut
to seven of the 56 models, each with its first variant and its default ones, and drops the tooltips, badges, taglines
and legacy ids. `identity` is zeroed.
