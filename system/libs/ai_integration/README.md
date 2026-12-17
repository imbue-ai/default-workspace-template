# ai_integration

Calls a model from code on one of the workspace's signed-in AI accounts: Anthropic, OpenAI, Gemini, Grok, Opencode Go, OpenRouter, or a key added through the API key option.
The `use-ai-integration` skill is the guide to using it: which account a call runs on, what each account type supports, and how calls are billed.

| Module | What it holds |
| --- | --- |
| `ai_integration.ai` | `complete()`, `run_task()`, `list_accounts()`, `list_providers()` and `pin_anthropic_key()` |
| `ai_integration.data_types` | The result and listing models (`AIResult`, `AIUsage`, `AIAccountListing`, `AIProviderListing`) and the `AIProvider`, `AIBilling`, `AIEffort` and `AIFailureKind` values |
| `ai_integration.errors` | `AICallError` and its subclasses; a `ProviderCallError`'s `kind` says why the provider refused the call |

The other modules are the pieces behind them: the account types (`account_types`), the account index (`account_index`), the account and credential reader (`ai_accounts`), a call on one account (`account_calls`), the effort levels each way of calling a model takes (`effort`), a codex account's model list and the model a ChatGPT completion runs on (`codex_models`), the litellm call on an Anthropic, OpenAI or Gemini API key (`litellm_call`), why a call failed (`failures`), and one package per harness CLI (`harnesses/claude`, `codex`, `antigravity`, `grok`, `pi_coding`), laid out like the chat app's `harnesses/` folders: its `runner` runs the CLI and its `failures` says why a run failed, which the chat app reads too. `harnesses/runner` is what every runner answers, and `harnesses/process` runs a CLI in a process group of its own.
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
`ai_integration.account_types` holds the kinds of account the chat signs in to, which it calls lanes: each one's provider, the harness it runs on and that harness's label, and the providers a pi key can be for. The chat adds how each signs in; `AIProvider` has one value per account type, and a test holds that.
Both are plumbing shared by the library and the chat, not part of the API an app calls (an app lists accounts with `list_accounts()`), so they are not frozen.

The reader refuses an index it cannot read whole, raising a `NoUsableAccountError`: one that is not UTF-8 or not a JSON object, has a newer version, or holds a field it does not know.
The chat writes the index with the same template commit's code, so the two agree; after an update that raises the index version, a long-running app or service that loaded the older library refuses the index until it restarts.
