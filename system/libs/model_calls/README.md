# model_calls

Calls a model from code on one of the workspace's signed-in AI accounts: Anthropic, OpenAI, Google, Opencode Go, OpenRouter, or a key added through the API key option.
The `use-ai-integration` skill is the guide to using it: which account a call runs on, what each account type supports, and how calls are billed.

| Module | What it holds |
| --- | --- |
| `model_calls.ai` | `complete()`, `run_task()`, `list_accounts()`, `list_providers()` and `pin_anthropic_key()` |
| `model_calls.data_types` | The result, account and listing models (`AIResult`, `AIUsage`, `AIAccountListing`, `AIProviderListing`) and the `AIProvider` and `AIBilling` values |
| `model_calls.errors` | `AICallError` and its subclasses |

The other modules are the pieces behind them: the account index reader (`ai_accounts`), one runner per CLI (`claude_p`, `codex_exec`, `agy_exec`, `pi_exec`), and the litellm call on an Anthropic or OpenAI API key (`litellm_call`).
Importing `model_calls.ai` loads pydantic and the standard library; litellm and openai are imported by a call on an API key.

## Who depends on it

- **An app or a service** links it by editable path, from its own directory: `uv add --editable ../../libs/model_calls`.
  A published app that keeps the link runs only inside a workspace made from the template, and installing it relocks it against that workspace's copy when its lock no longer holds.
- **A skill** adds `"model-calls"` to the dependencies in its `python/pyproject.toml`.
- **Code in the root environment** (a skill's script, a routine) imports it directly.

`use_ai_integration_skill.claude_p` re-exports the public names of `model_calls.claude_p`, for code that imports them from the skill's package.

## Its API only grows

Apps the template never sees, published from one workspace and installed in another, call this library at whatever version their workspace has, and a path dependency carries no version to hold a range of.
So the public names of `model_calls.ai`, `model_calls.data_types` and `model_calls.errors` change only by addition: no name or parameter is removed or renamed, and a new parameter has a default.
`api_surface_test.py` holds the surface as it was frozen and fails on a change that would break a caller.
