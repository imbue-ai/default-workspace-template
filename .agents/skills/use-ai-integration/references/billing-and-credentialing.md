# Billing and credentialing model

How each way of calling a model from code is billed and credentialed, and what
it shares with the user's own chats.

- [Billing buckets](#billing-buckets)
- [Why `claude -p` uses more than the direct API](#why-claude--p-uses-more-than-the-direct-api)
- [Credential resolution](#credential-resolution)
- [The mngr `claude -p` session-hook bug](#the-mngr-claude--p-session-hook-bug)
- [The footguns](#the-footguns)

## Billing buckets

| How the call is made | What it draws on | Shares the user's chat limits? |
|---|---|---|
| Anthropic API key (`ANTHROPIC_API_KEY`, direct or through a proxy; litellm) | Pay-per-token API account | No |
| `claude -p` on a Claude plan sign-in or long-lived token | The plan's usage limits | Yes |
| `claude -p` on a Console sign-in | Pay-per-token API account of that Console organisation | No |
| Interactive Claude Code / chat | The plan's usage limits | -- |
| OpenAI API key (direct or through a proxy; litellm, or `codex exec` on a pasted key) | Pay-per-token OpenAI API account | No |
| `codex exec` on a ChatGPT sign-in | The ChatGPT plan's usage limits | Yes |
| Interactive Codex chat | The ChatGPT plan's usage limits | -- |
| `agy` on a Google sign-in | The Google AI plan's quota (per token at Cloud API prices, on a Cloud project's Pay As You Go) | Yes |
| Gemini API key (direct or through a proxy; litellm, or `agy` on the key) | Pay-per-token Gemini API account of the key's project; through a proxy, the account the proxy calls Google on | No |
| Interactive Antigravity chat | The Google AI plan's quota on a sign-in; on a key, the same account as the Gemini API key row | -- |
| `grok -p` on a Grok Build sign-in | The plan's usage limits | Yes |
| Interactive Grok chat | The plan's usage limits | -- |
| `pi` on an Opencode Go key | The Opencode Go subscription (then its pay-as-you-go balance, once Extra Usage is on) | Yes |
| `pi` on OpenRouter or a per-token key added through the API key option | Pay-per-token account at that provider | No |
| `pi` on a coding or token plan key (ZAI Coding Plan, Kimi For Coding, Qwen Token Plan, Xiaomi MiMo Token Plan) | That plan's quota | Yes, with pi chats on the same key |

Anthropic's help centre ([Use the Claude Agent SDK with your Claude
plan](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan),
update dated 2026-10-07): `claude -p` and the Agent SDK on a plan sign-in draw
from the plan's usage limits, and the previously announced change to Agent SDK
usage was paused on 2026-06-15. The monthly API credits of Max, Ultra and Team
plans apply only to calls made with an API key from the plan's linked Console
organisation.

So on a subscription, calls from code and the user's chats spend the same
limits: a heavy flow can leave the user unable to chat until the limits reset.
Keep subscription flows small, measure before scaling, and suggest an API key
when the volume is high.

Three cases are reported one way and billed another. A Google sign-in on a
Cloud project's Pay As You Go is billed per token although the library reports
`subscription`. Opencode Go spends its pay-as-you-go balance after its limits
once Extra Usage is on. A coding or token plan key is reported
as `api_key`, but its `cost_usd` is pi's list price (or 0), not what the plan
charges.

## Why `claude -p` uses more than the direct API

Not the model -- the **default agent context it reloads per call**: the Claude
Code system prompt, all tool definitions, auto-discovered `CLAUDE.md` / skills,
and a multi-turn tool loop. The completion path (`complete()`, through
`claude_p_completion`) sheds nearly all of it (measured on this repo, Haiku, a
one-line prompt):

| Config | Turns | Context | Notes |
|---|---|---|---|
| Default `claude -p` | ~7 | ~238k | May wander off-task (e.g. tries to commit an unrelated file) |
| `--system-prompt` + `--tools ""` | 1 | ~13k | The residual ~13k is CLAUDE.md + skills |
| above **+ isolated cwd** | 1 | ~0.2k | What `claude_p_completion` does; CLAUDE.md not loaded |
| `--bare` (+ replace) | -- | -- | Strips CLAUDE.md/skills too, but **fails to auth keyless** |

- **`--tools ""` is a correctness fix, not just cost**: the default agent given a
  "just answer this" prompt will use tools and may do unrelated work.
- **The isolated cwd is the real context-bleed fix**: `claude -p` auto-discovers
  `CLAUDE.md` / `.claude` hooks from the *working directory*, so the completion
  path runs from a throwaway temp dir -- with no key and no `--bare` (which can't
  authenticate keyless: it needs `ANTHROPIC_API_KEY` or an `apiKeyHelper`).
  Without it, an empty or weak system prompt lets the ambient `CLAUDE.md` hijack
  the answer (about 1 in 5 trivial-prompt runs). The agentic task path does
  *not* isolate cwd -- it needs the repo context for file access.

`complete()` on a ChatGPT sign-in runs `codex exec` the same way: from an empty
temporary directory, with the account folder's `config.toml` and rules ignored
(`--ignore-user-config`, `--ignore-rules`), a read-only sandbox, and no session
saved (`--ephemeral`), so no `AGENTS.md`, MCP server or hook reaches the answer.
It is still an agent: the read-only sandbox lets it run commands that read any
file the user can, and `codex exec` has no system prompt option, so `system`
only leads the prompt. Untrusted input therefore goes to an account whose
completion has no tools. `complete()` on a Google sign-in is likewise an agent
turn, since it runs agy; on a Gemini API key it calls the Gemini API through
litellm, with no tools. `complete()` on a Grok sign-in runs `grok -p` from an
empty directory with no tools for one turn. See [providers.md](providers.md).

## Credential resolution

Each sign-in through the provider chooser is an account: a folder
`.minds/accounts/<id>/` in the user's home and a row in
`.minds/accounts/index.json` naming its provider. The library looks under
`$HOME`, where the chat writes them, and under the passwd home when only that
one holds an index (a Google chat runs its tools under a relocated `$HOME`). The library
reads the index on every call and picks the account as SKILL.md says; it never
takes the account from the calling process's `CLAUDE_CONFIG_DIR`,
`CODEX_HOME`, `PI_CODING_AGENT_DIR` or `GROK_AUTH_PATH`.

- **Anthropic.** `read_workspace_ai_credentials(account_dir=...)` resolves the
  key: the `data/.secrets/anthropic.env` snapshot first (with the snapshot's
  base URL, or none), then the account's `settings.json` `env` block; the
  process env is never read for a named account. With a key, `complete()`
  calls litellm with it (and its `ANTHROPIC_BASE_URL`, for a proxy) and
  `run_task()` hands it to `claude -p` through `--settings`, which outranks the
  account's own settings. Without one, `claude -p` runs with
  `CLAUDE_CONFIG_DIR` set to the account folder and authenticates itself from
  it (a `CLAUDE_CODE_OAUTH_TOKEN` in the settings env, or a sign-in in
  `.credentials.json`), so every call uses current auth. The child runs
  without the calling process's `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_BASE_URL` and `CLAUDE_CODE_OAUTH_TOKEN`: Claude Code copies its
  settings env into the commands it runs, so a script started from a chat
  carries the chat account's credential, which claude would otherwise prefer.
- **Keyed integrations pin their key at setup.** `write_anthropic_env_snapshot()`
  copies `ANTHROPIC_API_KEY` (+ `ANTHROPIC_BASE_URL`) into
  `data/.secrets/anthropic.env` -- a program-mediated copy, which is why the
  secrets guard allows it while refusing a direct read or write of the file --
  so a built service keeps billing that key after the user switches the
  workspace's sign-in. Re-keying is delete and re-snapshot. The subscription
  `CLAUDE_CODE_OAUTH_TOKEN` is never snapshotted: it cannot authenticate direct
  API calls.
- **OpenAI.** The account folder is a `CODEX_HOME`, and its `auth.json` says
  which kind it is. A pasted key (`{"auth_mode": "apikey", "OPENAI_API_KEY":
  "sk-..."}`) is called through litellm by `complete()` and through `codex exec`
  by `run_task()`, both at the endpoint the folder's `config.toml` names as
  `openai_base_url` (codex's own key for it, for a proxy), else at OpenAI;
  `codex exec` runs with that config ignored, so it is given the endpoint as
  `-c openai_base_url=...`. A `config.toml` that cannot be read, or names
  something that is not an http(s) URL, makes the account unusable. A ChatGPT
  sign-in is only ever used by `codex exec`, and by `codex app-server` asked
  for the account's models, with `CODEX_HOME` set to the account folder; the
  library never reads its tokens or its endpoint.
- **Google.** The account folder holds a sign-in
  (`.gemini/antigravity-cli/antigravity-oauth-token`) or a Gemini API key
  (`gemini_api_key`); the sign-in outranks the key, and an account with neither
  is signed out. On a key, `complete()` calls litellm with it. A key behind a
  proxy comes with the proxy's address (`gemini_base_url`), and both calls on
  the account go there in place of Google's API. `agy` runs with
  `HOME` set to a temporary folder holding only a link to the sign-in, or empty
  on a key, which agy gets in `GEMINI_API_KEY` (providers.md); with `AGY_CLI_DISABLE_AUTO_UPDATE=true`; and without the
  other variables that would sign it in or route it elsewhere: an inherited
  Gemini or Google API key (`GEMINI_API_KEY`, `GOOGLE_API_KEY`), Google Cloud default credentials
  (`GOOGLE_APPLICATION_CREDENTIALS`, `AGY_ADC_AUTH`, `CLOUDSDK_*`), Vertex and
  Cloud project settings (`GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`,
  ...), and agy's enterprise AI API Gateway (`AGY_LLM_GATEWAY_*`).
- **Grok.** The account folder holds grok's `auth.json`; without it the
  account is signed out. `grok -p` runs with `GROK_AUTH_PATH` naming that file,
  which grok reads and refreshes in place, `GROK_HOME` set to a temporary folder
  holding a copy of the account's `config.toml`, `GROK_SIGN_IN_CHOOSER=false`
  so a pasted key saved with the sign-in does not sign in, and without the
  calling process's `XAI_API_KEY` or any `GROK_*` or `CURSOR_*` variable, any of
  which would give grok another key, sign-in, endpoint or setting.
- **Opencode Go, OpenRouter and the API key option.** The account folder is
  pi's config directory, and its `auth.json` holds one key under pi's provider
  id. `pi` runs with `PI_CODING_AGENT_DIR` set to the folder, `--provider` and
  `--model` both given, and no provider key, AWS or Google Cloud credential,
  endpoint override or billing-account header (`OPENAI_ORG_ID`,
  `OPENAI_PROJECT_ID`, `OPENAI_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS`, ...) in
  its environment: given only `--provider`, pi picks its model among every
  provider it has a key for, so an inherited `ANTHROPIC_API_KEY` would move the
  call to Anthropic. An Anthropic entry holding a Claude subscription token
  (`sk-ant-oat...`) is refused: pi would send it as a plan sign-in.
- **Older copies of `claude_p.py`** resolve the account themselves:
  `$CLAUDE_CONFIG_DIR` when set (inside an agent, the chat's account), else the
  workspace's default Anthropic account.
- A call that cannot be made fails with a typed `AICallError` rather than
  hanging: `NoUsableAccountError`, `UnsupportedProviderError` (an account type
  code cannot call, or an unknown `provider`),
  `AccountAndProviderBothNamedError`, `EmptySystemPromptError`,
  `UnknownEffortError`, `ModelRequiredError` (a `pi` provider with no default
  model), `ProviderTimeoutError`, and `ProviderCallError` for a provider that
  refused the call. A `ProviderCallError`'s `kind` (an `AIFailureKind`) says
  why, or is `None` when the provider did not say; its subclasses
  `ProviderUsageLimitError` (the plan has run out until its limit lifts) and
  `ProviderAuthError` (the credential was refused, or its credit is spent) are
  the two a caller that can move to another account catches.

## The mngr `claude -p` session-hook bug

mngr sets `MAIN_CLAUDE_SESSION_ID` to mark its managed main session, and its
stop/readiness hooks are guarded on that variable. A child `claude -p` that
inherits it looks like the managed session and trips those hooks. The
`claude_p.py` helper unsets `MAIN_CLAUDE_SESSION_ID` in the child environment,
which neutralizes them. The library does the same for `claude -p`, and runs
`codex exec`, `agy`, `grok` and `pi` without `MNGR_AGENT_STATE_DIR`, so no child is
taken for the agent that started it -- one reason to call the library rather
than shelling out to a CLI yourself.

## The footguns

If an `ANTHROPIC_API_KEY` is configured (in the settings env block or the
process env), `claude -p` bills **full API rates** against the API account, not
the plan's usage limits. In a key-mode workspace a `claude -p` task path
therefore *is* real per-token spend. An unattended `claude -p` loop on an API
key can run up four-figure spend in days, so surface the projected cost before
scaling a flow.

`CODEX_API_KEY` in a `codex exec` process's environment (not `OPENAI_API_KEY`)
silently switches it to API billing on that key, whatever the account folder
holds. The library removes `CODEX_API_KEY`, `OPENAI_API_KEY` and
`CODEX_ACCESS_TOKEN` from the environment of every codex it runs, so only the
account folder decides how a codex call is billed.

A provider key in a `pi` child's environment (`GROQ_API_KEY`,
`ANTHROPIC_API_KEY`, ...) can take the call off the account, and
`GEMINI_API_KEY` does the same to `agy`; the library removes them from both,
and gives `agy` only the key of a Gemini API key account.
