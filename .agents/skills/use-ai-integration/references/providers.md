# Account types in detail

How the library calls each kind of account, what a call there can do, which
model runs when `model` is `None`, the effort levels each takes, and what the
CLI leaves in the account folder. SKILL.md has the summary table.

- [Effort](#effort)
- [Anthropic](#anthropic)
- [OpenAI](#openai)
- [Gemini](#gemini)
- [Grok](#grok)
- [Opencode Go, OpenRouter, and keys added through the API key option](#opencode-go-openrouter-and-keys-added-through-the-api-key-option)

## Effort

`effort=` takes an `AIEffort` or its value, cheapest first: `off`, `minimal`,
`low`, `medium`, `high`, `xhigh`, `max`; any other string raises
`UnknownEffortError` before anything runs. Each way of calling a model takes
some of the levels (the table below). A call runs at the level asked when it
is taken, else at the next one up, else at the highest, and `result.effort`
reports the level sent. `None` sends none,
so the model runs at its own default and `result.effort` is `None`; a `pi`
completion is the exception, run with thinking `off`.

| Calls | Through | Levels | Sent as |
|---|---|---|---|
| `complete()` on an Anthropic sign-in; `run_task()` on any Anthropic account | `claude -p` | `off`, `low` to `max` | `--effort`; `off` is `CLAUDE_CODE_DISABLE_THINKING=1` with `--effort low` |
| Any call on a ChatGPT sign-in; `run_task()` on an OpenAI key | `codex exec` | the model's own, as the account's model list names them; else `low` to `xhigh` | `-c model_reasoning_effort=` (`off` as `none`) |
| Any call on a Google sign-in; `run_task()` on a Gemini key | `agy` | `low` to `high` | `--effort` |
| Grok | `grok -p` | `low` to `high` | `--reasoning-effort` |
| Opencode Go, OpenRouter, API key option | `pi` | `off` to `max` | `--thinking` |
| `complete()` on an Anthropic, OpenAI or Gemini key | litellm | `off` to `max` on Anthropic, to `xhigh` on OpenAI, to `high` on Gemini, less what litellm's model map rules out | `reasoning_effort` (`off` as `none`) |

- The CLI can move the level again for its model. Claude Code ignores
  `--effort` on a model without effort levels (Haiku 4.5), where every level
  from `low` up runs the same; pi fits `--thinking` to the model.
- agy and grok take levels per model, and a model may refuse a level it lacks
  or take none at all. `low` to `high` is what every model with levels in agy's
  lists and in grok 2.0.13's default list takes, so a call there never sends
  `xhigh` or `max`, even to a model that takes them.
- litellm sends a model no effort when it does not know the model to take one
  (such as `DEFAULT_GEMINI_API_MODEL` in litellm 1.93's own map), and then
  `result.effort` is `None`; it sends `xhigh` and `max` only to a model its map
  says takes them, or to one its map does not know.
- More effort spends more output tokens: more of a plan's usage limits, or more
  dollars on a key.

## Anthropic

- **Claude plan, long-lived token, Console sign-in**: `claude -p` with
  `CLAUDE_CONFIG_DIR` set to the account folder. `complete()` disables every
  tool, replaces the system prompt with `system` and runs from an empty
  directory; `run_task()` bypasses permission prompts in `cwd`. Default model:
  `DEFAULT_ANTHROPIC_MODEL`.
- **API key**: `complete()` calls litellm with the key (and its proxy base
  URL); `run_task()` hands the key to `claude -p`. A key pinned with
  `pin_anthropic_key()` is used for every account added under the Anthropic
  option.
- An Anthropic key added through the API key option is a `pi` account (below):
  it is never pinned, and a Claude subscription token (`sk-ant-oat...`) pasted
  there is refused, because pi would send it as a plan sign-in. Add such a token
  under the Anthropic option's "Get a long-lived token".

## OpenAI

- **ChatGPT plan**: `codex exec` with `CODEX_HOME` set to the account folder.
  `complete()` runs from an empty directory in a read-only sandbox, with the
  account's config and rules ignored. It is still an agent that can run
  commands that read files, and `system` only leads the prompt.
- **Default model on a ChatGPT plan**: `complete()` runs the newest model of
  OpenAI's smallest families the account offers (`luna` or `mini`, e.g.
  `gpt-6-luna`), else the account's own (`result.model` is `None`); when the
  account refuses the small model, the call runs again on the account's own,
  within the same `timeout_seconds`, unless the refusal is a usage limit or a
  refused credential, which the account's own would meet too. `run_task()`
  runs the account's own. The account's model list is the one kept in the
  account folder
  (`minds_codex_model_options.json`). A folder that keeps none has its codex
  asked for it (`codex app-server` with `CODEX_HOME` set to the folder, for up
  to 30 seconds) by the first `complete()`, or the first `run_task()` naming an
  effort, and the answer kept there; a folder whose codex fails to answer is
  not asked again for five minutes.
- **API key**: `complete()` calls litellm (default `DEFAULT_OPENAI_API_MODEL`);
  `run_task()` runs `codex exec` on the key, which reports no cost. Both send
  the key to the endpoint the account folder's `config.toml` names as
  `openai_base_url` (codex's own key for it), else to OpenAI.
- `run_task()` on either runs `codex exec` in `cwd` with codex's own sandbox
  off (`danger-full-access`).

## Gemini

A Gemini account holds either a Google sign-in or a Gemini API key; when its
folder holds both, the sign-in is used. On a key, `complete()` calls the Gemini
API through litellm with the key, with no tools. A key behind a proxy comes with
the proxy's address (`gemini_base_url` in the account folder, the host root it
serves the Gemini API from): litellm is given that address with `/v1beta`, and
agy gets it in `GOOGLE_GEMINI_BASE_URL`.

Every other call runs `agy` (the Antigravity CLI) in print mode, with its
self-updater off and `HOME` set to a new temporary folder. On a sign-in, that
folder holds only a link to the account's sign-in
(`.gemini/antigravity-cli/antigravity-oauth-token`); agy writes its token in
place, so a token refresh reaches the account through the link. On a key, it
starts empty, and agy runs with the key in `GEMINI_API_KEY` and the session
setting `"modelProvider": "gemini"`, without which agy ignores the key. The
folder is deleted when the call ends, however it ends, with everything agy saved under
it (the conversation, its subagents' conversations, the conversation index, the
logs). Nothing carries over between calls: agy downloads its browser into its
home on first use, so a `run_task()` that drives a browser downloads it on
every call. The prompt goes on standard input; agy has no system-prompt option,
so `system` (or `instructions`) leads the prompt.

- `complete()` on a sign-in runs from an empty directory with session settings
  that pin agy's Default mode and ask for approval of every command and file
  edit, which no one is there to give. It is still an agent turn: agy has no tools-off
  option, and tools that need no approval (such as reading web pages, where
  agy's own permission settings allow it) stay available.
- `run_task()` approves every tool (`--dangerously-skip-permissions`) in
  `cwd`. agy will not take a folder with a dot-prefixed path segment as its
  project, so for such a `cwd` the library runs it from a link under `/tmp`.
- Default model through agy: the account's own (`result.model` is `None`). To
  choose one, pass a slug from
  `HOME=/home/user/.minds/accounts/<id> AGY_CLI_DISABLE_AUTO_UPDATE=true agy models`
  on a signed-in account. `run_task()` on a key takes a slug for one of the
  Gemini API's models, which agy lists from its own binary for any key value,
  so a placeholder lists them without the account's key:
  `GEMINI_API_KEY=placeholder AGY_CLI_DISABLE_AUTO_UPDATE=true agy --settings '{"modelProvider":"gemini"}' models`.
- `complete()` on a key takes a Gemini API model id (`gemini-4-neon`), not
  agy's slug with its effort suffix (`gemini-4-neon-high`). Default model:
  `DEFAULT_GEMINI_API_MODEL`.
- Billing on a sign-in: the Google AI plan's quota, reported as `subscription`;
  agy reports tokens, not dollars. A Workspace sign-in on a Google Cloud
  project's Pay As You Go is billed per token at Cloud API prices instead,
  which the library cannot tell apart.
- Billing on a key: per token to the key's Gemini API project, reported as
  `api_key`. `complete()` reports litellm's price as `result.cost_usd`; agy
  reports no cost, so on `run_task()` it is `None`.

## Grok

A Grok account is a Grok Build sign-in through Cursor: its folder holds grok's
`auth.json` and the `config.toml` the chat seeds beside it, and an account
without `auth.json` is signed out. Every call runs `grok -p --output-format json`
with `GROK_HOME` set to a new temporary folder holding a copy of that
`config.toml`, and `GROK_AUTH_PATH` naming the account's `auth.json`, which grok
reads and refreshes in place. grok runs with the isolation pins mngr sets on
every grok it runs (no Claude, Cursor or Codex config, changelog offline), with
`GROK_SIGN_IN_CHOOSER=false` (a pasted key saved with the sign-in does not sign
in), and without the calling process's `XAI_API_KEY`, `GROK_*`, `CURSOR_*` and
`MNGR_AGENT_STATE_DIR`. The folder is deleted when the call ends, however it
ends, with the session, logs and agent-host state grok saved under it. The
prompt goes on standard input.

- `complete()`: one turn with no tools (`--tools` and `--disallowed-tools` leave
  none, web search off, `--max-turns 1`), `system` as the system prompt
  (`--system-prompt-file`, a file beside the empty directory grok runs in), the
  prompt sent as given (`--verbatim`). grok 2.0.15 ignored a replaced system
  prompt on grok-4.7 over Cursor-managed inference, with a warning on stderr,
  so `system` also leads the prompt.
- `run_task()`: grok's default tools, web search included, each approved
  (`--always-approve`), in `cwd`, with `instructions` leading the prompt. grok
  has not trusted `cwd`, so it loads none of its `AGENTS.md`, project skills,
  MCP servers or hooks: put what the task needs in `instructions`.
- Only a turn that ended on `end_turn` answers: a refusal, a cut-off at the
  token limit or the turn limit raises `ProviderCallError`.
- Default model: the account's own; `result.model` is the model grok reports.
  To choose one, pass an id from
  `GROK_HOME=$(mktemp -d) GROK_AUTH_PATH=/home/user/.minds/accounts/<id>/auth.json grok models`
  on a signed-in account.
- Billing: the plan's usage limits, reported as `subscription`, with token
  counts and no cost.

## Opencode Go, OpenRouter, and keys added through the API key option

`pi` with `PI_CODING_AGENT_DIR` set to the account folder, `--provider` set to
the one provider in the folder's `auth.json`, an explicit `--model`, and no
provider key, endpoint or billing-account variable in its environment, so the
call runs on that key alone. The prompt goes on standard input; pi drops its
leading and trailing whitespace.

- `complete()`: no tools, `system` in place of pi's own prompt (pi appends only
  the working directory's path), thinking `off` unless `effort` names a level,
  no session saved, and no `AGENTS.md` or `CLAUDE.md`, extensions, skills or
  prompt templates, from an empty directory. An empty `system` raises `EmptySystemPromptError`, since pi
  would run its coding-agent prompt instead.
- `run_task()`: pi's default tools (read, bash, edit, write) and its coding
  prompt with `instructions` appended, in `cwd`, where it reads `AGENTS.md`.
  pi has no approval step and no web tool.
- Default model: `DEFAULT_PI_MODELS[provider]`, pi's own default for that
  provider, except the small `DEFAULT_ANTHROPIC_MODEL` and
  `DEFAULT_OPENAI_API_MODEL` for Anthropic and OpenAI keys. A provider with no
  entry raises `ModelRequiredError`; pass `model=`.
- Model ids are pi's ids for the provider, e.g. `anthropic/claude-sonnet-4.5`
  on OpenRouter. List them with
  `PI_CODING_AGENT_DIR=/home/user/.minds/accounts/<id> pi --list-models <search>`
  and pass an exact id: pi matches a partial id to the closest model, and runs
  an unknown id as a custom model priced like the provider's default, while
  `result.model` still echoes the id passed.
- Billing: Opencode Go is a subscription (`subscription`, no cost). Once Extra
  Usage is on (the default on Go Teams) it falls back to the pay-as-you-go
  balance after its limits. Every other key is
  `api_key`, and `cost_usd` is pi's price for the tokens. A coding or token
  plan's key (ZAI Coding Plan, Kimi For Coding, Qwen Token Plan, Xiaomi MiMo
  Token Plan) draws on the plan's quota, shared with pi chats on that key, and
  its `cost_usd` is pi's list price, or 0, not what the plan charges.
- pi retries a failed model request up to three times before the call raises,
  and keeps a model catalogue cache, `models-store.json`, in the account
  folder. Concurrent calls on one account share that file.
