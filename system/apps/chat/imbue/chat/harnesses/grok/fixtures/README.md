# Grok common transcripts recorded on a stub model

Each `.jsonl` file is the `events/grok/common_transcript/events.jsonl` that mngr's grok plugin wrote for
one agent, which is the file `harnesses/grok/watcher.py` reads. They were recorded on 2026-12-08 from
Grok Build 2.0.13 running against the stub model server in mngr's `imbue/mngr_grok/testing.py`, with mngr
at the commit that adds tool results to grok's transcript (imbue-ai/mngr-internal#3759). No real account ran a
turn, and every prompt is a stub trigger word with a few neutral words after it.

| File | What the agent was sent |
| --- | --- |
| `shell_call.jsonl` | `TOOLTEST`: one `Shell` call that exits 0 |
| `failed_call.jsonl` | `BADCALL`: a `Shell` call with no command, which grok cannot run; then a `Shell` command that exits 3 |
| `foreground_subagent.jsonl` | `SUBAGENTFG`: a `Task` call that waits for its subagent |
| `background_subagent.jsonl` | `SUBAGENTBG`: a `Task` call in the background, then the turn grok starts itself when the subagent ends |
| `cancelled_turn.jsonl` | `SLOWTOOL`, then Ctrl+C while the `Shell` call ran; then a plain prompt |
| `queued_message.jsonl` | `SLOWTEST`, and a second message sent while that turn ran |
| `compact.jsonl` | a plain prompt, `/compact`, a plain prompt |
| `failed_turn.jsonl` | `FAILTEST`: the model request answers HTTP 400; then a plain prompt |
| `auth_failed_turn.jsonl` | the model request answers HTTP 401 |

The stub has no trigger for a failing command or a rejected credential, so the recording run added one of
each to it: a `Shell` call of `echo failing-output; exit 3`, and an HTTP 401 answer with an
`authentication_error` body.

The files are as mngr wrote them, except that every path on the recording machine was replaced with one
under `/scratch/`.

## Sign-in screens

`sign_in_screens.json` holds what `grok login` printed on Grok Build 2.0.13, run in a container from the workspace
image with a scratch home and no browser, and stopped before any sign-in was approved: `login` with
`GROK_SIGN_IN_CHOOSER=false` (`grok login --device-auth` printed the same page), and `login_server_unreachable` with
the container's network off. The page's `challenge` and `uuid` are placeholders. With the menu not pinned off, grok
first asked "Choose a sign-in method" (Cursor or Grok), and both rows led to a cursor.com page. Left alone, grok was
still waiting on the page after 1000 seconds. No finished sign-in is recorded: that needs a page approved in a
browser.
