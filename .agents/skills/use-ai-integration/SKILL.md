---
name: use-ai-integration
description: Use when writing or reasoning about code that calls an AI model -- an AI-driven app or service, an AI integration, or a skill's scripted [ai-script] step. Covers the library that calls any of the workspace's signed-in AI accounts (Anthropic, OpenAI, Gemini, Opencode Go, OpenRouter, API keys), which account a call uses, what each account type supports from code, the three scenarios (one-shot completion, one-shot agentic task, full agent), and the cost and usage-limit model.
metadata:
  author: imbue
---

# Calling a model from code

This is the shared reference for calling a model from code. Whatever sent you
here -- building an AI-driven app or service, scripting a skill's `[ai-script]`
step, or adding an AI integration elsewhere -- supplies the framing; this skill
is the how.

One library does it: `ai_integration.ai` (in `system/libs/ai_integration`), with
`complete()` and `run_task()`. Each call runs on one of the workspace's signed-in accounts:
through the vendor's own CLI (`claude -p`, `codex exec`, `agy`, `pi`) on a
sign-in or key, and through litellm on an Anthropic, OpenAI or Gemini API key.
Never hand-roll a litellm or CLI call: the library picks the account and its
credential, keeps the child process from being mistaken for the agent that
started it, keeps no transcript of the call, and reports how it was billed.

## Contents

- [Pick the scenario](#pick-the-scenario-weakest-that-does-the-job)
- [Which account a call uses](#which-account-a-call-uses)
- [What each account type supports](#what-each-account-type-supports)
- [Adding the library](#adding-the-library)
- [Scenario 1: one-shot completion](#scenario-1-one-shot-completion)
- [Scenario 2: one-shot agentic task](#scenario-2-one-shot-agentic-task)
- [Scenario 3: full agent](#scenario-3-full-agent)
- [Pinning an Anthropic API key](#pinning-an-anthropic-api-key)
- [Cost and usage limits](#cost-and-usage-limits)

## Pick the scenario (weakest that does the job)

The call falls into one of three scenarios, by how much agency the model
needs. Pick the weakest -- it is cheaper, faster, and simpler.

1. **One-shot completion** (`complete()`) -- no agency: classify, summarize,
   extract, rewrite, answer-from-context. One prompt, one response, no tools.
   The common case.
2. **One-shot agentic task** (`run_task()`) -- a single self-contained job that
   needs tools or file access ("read this file and act", "summarize the diff
   with the repo open"). On an Anthropic account this is also how you **search
   the web**.
3. **Full agent** -- a full, possibly long-running agent that runs in its **own
   git worktree** (a `launch-task` worker). Reach for this over scenario 2 when
   the model edits code that must be tested and validated, or when several
   agents work in the same repo and their changes must not collide. **User- or
   error-triggered only, never an autonomous loop**, with a tightly-scoped task.

## Which account a call uses

An app or skill passes `provider=` (or `account=`, to keep one particular key)
from a named constant at the top of the file, so the account it calls is
chosen on purpose and in plain sight.

With neither `account` nor `provider`, a call runs on the workspace's default
account: the pinned default, else the oldest. Unlike a new chat, it never runs
on an account for having been used last. The chat's own account and any
credential in the process environment are ignored, so a call can run on
another account than its chat. Accounts are read on every call. Code cannot
call a Grok account: the default passes over one, and a call naming one raises
`UnsupportedProviderError`.

To stay on one provider, pass it: `provider="openai"` (or `anthropic`,
`google` for Gemini, `opencode-go`, `openrouter`, `api-key`) runs on the pinned
default if it is one of that provider's accounts, else the provider's oldest.
A provider can hold a plan sign-in and a key (Anthropic, OpenAI, Gemini), and
`api-key` holds keys of different vendors: to keep one account, pass
`account="<id>"` (an id lasts until its account is removed). An app whose user
picks lists `list_providers()` by `label` and passes the chosen row's
`provider` as `provider=`; its `account_id` is the account that call runs on
(`list_accounts()` lists every account):

```bash
uv run --no-sync python -c "from ai_integration.ai import list_providers; [print(row) for row in list_providers()]"
```

## What each account type supports

| Signed in with | `complete()` | `run_task()` | Cost reported | Billed as |
|---|---|---|---|---|
| Anthropic: Claude plan or long-lived token | `claude -p`, no tools | `claude -p` | -- | the plan's usage limits |
| Anthropic: API key (also through a proxy) | litellm, no tools | `claude -p` on the key | yes | per token |
| Anthropic: Console sign-in | `claude -p`, no tools | `claude -p` | yes | per token |
| OpenAI: ChatGPT plan | `codex exec`, an agent | `codex exec` | -- | the plan's usage limits |
| OpenAI: API key (also through a proxy) | litellm, no tools | `codex exec` on the key | `complete()` only | per token |
| Gemini: Google sign-in | `agy`, an agent | `agy` | -- | the plan's usage limits |
| Gemini: API key | litellm, no tools | `agy` on the key | `complete()` only | per token |
| Opencode Go | `pi`, no tools | `pi` | -- | the subscription |
| OpenRouter, or a key added through the API key option | `pi`, no tools | `pi` | yes | per token |

On a ChatGPT or Google sign-in a completion is an agent turn that can still
read files (and, on a Google sign-in, fetch web pages), so untrusted text
(emails, web pages, other people's messages) goes to an account whose
`complete()` has no tools: Anthropic or a `pi` provider (`provider=`), or an
OpenAI or Gemini key (`account=`).

Model ids, flags, billing caveats and what each CLI leaves in the account
folder: [references/providers.md](references/providers.md).

## Adding the library

- **A skill**: add `"ai-integration"` to the dependencies in its
  `python/pyproject.toml`, run `uv lock` and then `uv sync --all-packages` at the
  repo root, and import `ai_integration.ai` inside the subcommand function that
  calls the model: importing it loads pydantic, which an entry point may not
  load at import (`.agents/shared/references/running-python.md`).
- **An app or service** (its own uv project under `system/apps/<name>/` or
  `system/services/<name>/`): from that directory run

  ```bash
  uv add --editable ../../libs/ai_integration
  ```

  and restart it the usual way; its program syncs its own venv at start. A
  published app that keeps this dependency runs only inside an Imbue Studio
  workspace.

New code imports the library rather than copying `claude_p.py`; existing
copies keep working.

## Scenario 1: one-shot completion

```python
from ai_integration.ai import complete

CLASSIFY_PROVIDER = "anthropic"  # complete() has no tools there: the email is untrusted
CLASSIFY_MODEL = None  # None runs the account's default model

result = complete(
    "Classify this email's intent:\n\n" + email_body,
    system="You are an email triage classifier.",
    model=CLASSIFY_MODEL,
    provider=CLASSIFY_PROVIDER,
)
print(result.text, result.billing, result.usage)
```

- **Tools**: none on Anthropic, a `pi` account or an OpenAI or Gemini key; an
  agent on a ChatGPT or Google sign-in, where `system` only leads the prompt. A
  step that needs a tool, web search included, is scenario 2.
- **Usage can be missing**: `result.usage` is `None` when the account's CLI
  reports no token counts; check it before reading its fields.
- **Every call is logged**: each `complete()` and `run_task()`, failed or
  timed out included, appends one line of metadata (caller, account, model,
  outcome, tokens, cost; never the prompt or answer) to
  `data/.state/ai_calls/<UTC day>.jsonl`, which the Usage app reads. Pass
  `caller="<app or routine name>"` so the user sees who spent it; without it
  the call is named by `$AI_CALLER`, else the script (one in an app's
  folder counts as that app), else the supervisord program.
- **One prompt, no streaming**: put a conversation's earlier turns in the
  prompt text; the answer arrives whole.
- **The model is set in the code**: a top-of-file constant beside the
  provider's, plus a `--model` override, independent of the chat's `/model`.
  Each account type's default for `None` is in providers.md.
- **Calls are synchronous.** Once a few items give good results, run a batch on
  a `concurrent.futures.ThreadPoolExecutor`: dozens of workers on an API key
  through litellm, but a few on a CLI account (`claude -p`, `codex`, `agy`,
  `pi`), where each worker is a whole agent process; measure, and back off on
  rate limits.
- **Structured output**: ask for JSON matching a pydantic model, validate it,
  and on a validation error retry once with the error appended to the prompt.
- **Errors** (`ai_integration.errors`): `AICallError` and its
  subclasses `NoUsableAccountError`, `UnsupportedProviderError` (an account
  type code cannot call, or an unknown `provider`), `AccountAndProviderBothNamedError`,
  `EmptySystemPromptError`, `ModelRequiredError` (a `pi` provider with no
  default model), `ProviderCallError` and `ProviderTimeoutError`. Let them
  fail the step loudly.

## Scenario 2: one-shot agentic task

```python
from ai_integration.ai import run_task

DRAFT_PROVIDER = "anthropic"

result = run_task(
    "Read data/.apps/email-triage/latest.json and draft a reply using templates/.",
    instructions="Only touch files under data/.apps/email-triage/.",
    provider=DRAFT_PROVIDER,
    cwd="/home/user/workspace",
)
```

It runs the account's CLI with every approval skipped, in `cwd` (by default
the current directory) with file and shell access, so scope `instructions`
tightly and never give it untrusted input. `instructions` layer on the CLI's
default agent rather than replace it. On an Anthropic account the agent can
search the web; on any other account, fetch the pages in code and pass their
text to `complete()`. Per-call overhead dominates, so **batch** items into
fewer, larger calls rather than one call per item.

## Scenario 3: full agent

A `launch-task` worker gives the run its own branch and worktree; scenario 2
runs in the caller's own working directory. Launch the worker synchronously and collect its structured result -- do not wrap
it; call the script directly:

```bash
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch-sync \
  --name email-triage-fix-123 --template worker \
  --runtime-dir data/.apps/email-triage/fix-123 \
  --task-file  data/.apps/email-triage/fix-123/task.md \
  --timeout 30m --result-json data/.apps/email-triage/fix-123/result.json
```

It launches, waits for the worker's finish report in the foreground, writes a JSON
result (`timed_out`, `type`, `name`, `body`, `branch`, `raw_report`,
`destroy_failed`) to `--result-json`, and destroys the worker and any
sub-workers it launched (the `mngr/<name>` branch survives; a destroy that
left something behind sets `destroy_failed` and exits non-zero, with the
result still written).
Write the task file first with `finish_report_path` frontmatter
(see the `launch-task` skill). **User- or error-triggered, tightly scoped** -- a
broad unattended launch is how cost and time run away.

## Pinning an Anthropic API key

When the account an integration calls was added under the Anthropic option and
its listing shows `billing` `api_key`, pin its key once, while setting up, so
the integration keeps billing that key after the user switches sign-in:

```bash
uv run --no-sync python -c "from ai_integration.ai import pin_anthropic_key; print(pin_anthropic_key())"
```

That pins the account a `provider="anthropic"` call runs on, the default too
when that is an Anthropic account; pass `pin_anthropic_key("<id>")` for one
named with `account=`. It snapshots that account's key (and the proxy base URL
that goes with it) into `data/.secrets/anthropic.env`, and refuses any other
account.

- Only the key and base URL go in the snapshot, never a subscription token
  (`CLAUDE_CODE_OAUTH_TOKEN`; the writer refuses it).
- The snapshot pins **every** call from code on an Anthropic-option account,
  `complete()` and `run_task()`, to that key; `result.account_id` still names
  the account. A key added through the API key option runs on `pi`, unpinned.
- To retire an integration, delete `data/.secrets/anthropic.env` when the user
  asks; to re-key it, delete the file and run the snapshot writer again.
- Never edit the file: the snapshot writer is the one program-mediated copy the
  secrets guard allows, and the guard refuses direct reads and writes of
  `data/.secrets/` (see the `connect-external-service` skill).

## Cost and usage limits

Read `result.billing`:

- `"subscription"`: the call drew on the plan's usage limits, the same limits
  the user's own chats use. `result.cost_usd` is `None`; never quote a dollar
  figure for it. Describe its volume in calls and tokens (`result.usage`).
- `"api_key"`: billed per token, and `result.cost_usd` is the dollars (`None`
  when litellm has no price for the model, and for `codex exec` and `agy` on a
  key, which report none; on a `pi` account it is pi's list price, not a coding
  or token plan's charge).

**Measure before scaling, don't guess.** Run **one real unit** of the work, read
its usage (and its cost, on a key) and wall-clock, and extrapolate to the full
run (`N x per-unit`, plus retries, divided by your pool size for wall-clock).
Tell the user before turning on a volume flow, worded by `result.billing`:

- Subscription: how many calls, and that they use the same limits as the
  user's own chats, with no dollar figure. "Summarizing 5 emails took 12
  seconds. All 150 would take about 6 minutes and 150 small calls, which use
  some of your plan's usage limits, the same ones your chats use."
- API key: dollars. "Summarizing 5 emails took 12 seconds and cost $0.013. All
  150 would take about 6 minutes and cost about $0.40 on your API key."

Only when the user asks what a subscription flow would cost on a key,
reprice `result.usage` with litellm's `cost_per_token` for a named model, as an
estimate.

See [references/billing-and-credentialing.md](references/billing-and-credentialing.md)
for the billing buckets, whose use a plan sign-in covers, how credentials are
resolved, and the footguns (a stray provider key in the environment switches a
CLI to that key).
