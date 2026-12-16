One small chat, written once and read by both counting implementations (the chat card and the Usage page).

- `main_session.jsonl`, `helper_session.jsonl`: the chat's Claude session files (the main conversation and one helper).
- `common_transcript.jsonl`: the same main conversation as mngr's agent history records it (helper replies are not in it),
  made from `main_session.jsonl` by mngr's own converter, never by hand (see below).
- `model_prices.json`: the list prices both price the chat at, in the chat app's saved-table format (LiteLLM's entries).
- `expected.json`: the totals both must report when the chat runs on a pay-per-use account with no cost of its own
  reported. New input is fresh input plus cache writes; cached is cache reads; `cost_usd` is each reply's tokens at
  the list prices (uncached input, cache writes, cache reads and output each at its own rate).

Each response is written as two lines with the same response id and counts once. In the helper's session each response's
first line reports fewer output tokens than its last, and the last one is what counts, so both apps' last-line rule is
tested (`expected.json` holds the last lines' figures; counting the first lines would give 2 helper output tokens, not
35). The main session's two lines of a response report the same tokens: the Usage page reads the main conversation
from mngr's converted history, and the converter keeps a response's first line's tokens (below), so a main response
whose lines differed would be counted differently by the two apps. Recent real Claude Code session files write the
same usage on every line of a response. All text is placeholder.
Used by `system/apps/chat/imbue/chat/shared_counting_test.py` and `system/apps/usage/src/usage/shared_counting_test.py`.

`common_transcript.jsonl` is regenerated after any change to `main_session.jsonl`, from the repo root, with the converter
of the mngr the workspace pins (here `imbue-mngr-claude` 0.3.1), as at a turn's end:

```bash
rm system/testdata/usage_counting/common_transcript.jsonl
uv run --no-sync python -c "
import sys
from imbue.mngr_claude.resources import common_transcript_convert as c
c.convert(sys.argv[1], sys.argv[2], is_input_complete=True, agent_id='agent-0123456789abcdef0123456789abcdef')
" system/testdata/usage_counting/main_session.jsonl system/testdata/usage_counting/common_transcript.jsonl
```

That converter writes one step per response, with the response's first line's tokens, and leaves out a response with
no text, reasoning or tool call (a redacted-reasoning-only one). The chat reads the session file itself and counts
such a response, so a fixture with one would make the two disagree; this one has none.
