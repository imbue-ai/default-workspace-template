# ai_integration

Calls a model from code on one of the workspace's signed-in AI accounts: Anthropic, OpenAI, Gemini, Opencode Go, OpenRouter, or a key added through the API key option.
The `use-ai-integration` skill is the guide to using it: which account a call runs on, what each account type supports, and how calls are billed.

| Module | What it holds |
| --- | --- |
| `ai_integration.ai` | `complete()`, `run_task()`, `list_accounts()`, `list_providers()` and `pin_anthropic_key()` |
| `ai_integration.data_types` | The result and listing models (`AIResult`, `AIUsage`, `AIAccountListing`, `AIProviderListing`) and the `AIProvider` and `AIBilling` values |
| `ai_integration.errors` | `AICallError` and its subclasses |

`ai_integration.call_log` writes the call log: every `complete()` and `run_task()`, whether it succeeds, fails or times out, appends one JSON line to `data/.state/ai_calls/<UTC day>.jsonl` (`$AI_CALL_LOG_DIR` overrides the folder).
A line holds `call_id`, `started_at`, `ended_at`, `caller`, `account_id`, `provider`, `billing`, `model`, `kind` (`complete` or `task`), `outcome` (`ok`, `error` or `timeout`), `usage` (`input_uncached`, `cache_read`, `cache_write`, `output`, or null when the CLI reported none), `cost_usd`, `error_class` and `pid` (the process that made the call); never prompt or answer text.
The caller is the `caller=` argument, else `$AI_CALLER`, else `script:<path>` (the script's absolute path), else `$SUPERVISOR_PROCESS_NAME`, else null.
The script comes before the supervisord program because every process a supervised program starts inherits its name, the terminals' included: a script run from a terminal is named by its path, and an app's own entry point, under `system/apps/<app>/` or its venv, is one the Usage app files under that app. The program names only a run with no script (`python -c`).
Each line is one `write()` of under 4 KB to an `O_APPEND` file, which on a local Linux filesystem lands whole, so concurrent processes do not interleave; a failure to log is reported once per process and never reaches the call. A line that follows a write cut short (a full disk) starts with a newline, so it is not glued onto the torn one. `cost_usd` is a `Decimal` in the code and a JSON number in the line.
The library keeps the log's size in hand itself: the call that starts a new day's file deletes the day files more than 400 days old, whether or not anything reads them.
The workspace's Usage app reads these files.

The other modules are the pieces behind them: the account types (`account_types`), the account index (`account_index`), the account and credential reader (`ai_accounts`), a call on one account (`account_calls`), one runner per CLI (`claude_p`, `codex_exec`, `agy_exec`, `pi_exec`), and the litellm call on an Anthropic, OpenAI or Gemini API key (`litellm_call`).
An app imports only those three; the other modules change from one template release to the next.
Importing `ai_integration.ai` loads pydantic, imbue-common's model base and the standard library; litellm and openai are imported by a call on an API key.

## Who depends on it

- **An app or a service** links it by editable path, from its own directory: `uv add --editable ../../libs/ai_integration`.
  The app's own lock picks litellm, openai and pydantic within the major versions the template's lock tests (the bounds in `pyproject.toml`), and imbue-common at the commit the workspace pins mngr to, whatever its bound says, because the library's workspace sources apply; the link adds about 240 MB to its venv, most of it litellm.
  A published app that keeps the link runs only inside a workspace made from the template, and installing it relocks it against that workspace's copy when its lock no longer holds.
- **A skill** adds `"ai-integration"` to the dependencies in its `python/pyproject.toml`.
- **Code in the root environment** (a skill's script, a routine) imports it directly.

## Its API only grows

Apps the template never sees, published from one workspace and installed in another, call this library at whatever version their workspace has, and a path dependency carries no version to hold a range of.
So the public names of `ai_integration.ai`, `ai_integration.data_types` and `ai_integration.errors` change only by addition: no name, parameter or field is removed or renamed, and a new parameter or field has a default.
`api_surface_test.py` holds the surface as it was frozen and fails on a change that would break a caller, and on a public name added to the three modules without being frozen.

## The account index

`ai_integration.account_index` holds the account index the chat app writes, `.minds/accounts/index.json`: its models, its one reader, where the accounts live, each account's label (`Anthropic 2 (Claude Code)`), and the rule for the default account (pinned, else most recently used, else oldest, for a new chat; pinned, else oldest, for a call from code).
`ai_integration.account_types` holds the kinds of account the chat signs in to, which it calls lanes: each one's provider, the harness it runs on and that harness's label, and the providers a pi key can be for. The chat adds how each signs in; `AIProvider` has one value per account type but Grok, which code cannot call, and a test holds that.
Both are plumbing shared by the library and the chat, not part of the API an app calls (an app lists accounts with `list_accounts()`), so they are not frozen.

The reader refuses an index it cannot read whole, raising a `NoUsableAccountError`: one that is not UTF-8 or not a JSON object, has a newer version, or holds a field it does not know.
The chat writes the index with the same template commit's code, so the two agree; after an update that raises the index version, a long-running app or service that loaded the older library refuses the index until it restarts.
