# Recreating the old workspace's chats here

Bringing chats across is a **supported mngr operation, not file surgery**:
`mngr create --adopt <session.jsonl>` copies a session into a newly created agent
and resumes that conversation. The system interface renders a tab from that JSONL
regardless of process state, and a dormant agent revives on its first message. So
every old chat can be recreated faithfully and left **stopped** -- full history, no
running processes, no tab clutter.

Bring **every** live agent over rather than curating a subset. Recreation is cheap and
reversible; pruning is the user's call, and they make it once the chats are
here, not before.

## Contents

- 1. Enumerate the agents
- 2. Why the history file is load-bearing
- Accounts
- 3. Stage the session files locally
- 4. Recreate, dormant
- Chats an app made
- Chat rooms
- 5. Why the primary agent is excluded

## 1. Enumerate the agents

`migrate_workspace.py list-agents --host-dir <host_dir> --accounts-dir <home>/.minds/accounts`
does this in one batched remote read. What it reads, and why:

- **`<host_dir>/agents/<agent_id>/data.json`** -- every agent still present on the
  source, running *or* stopped-but-not-destroyed. Note the directory is keyed by
  **agent id**, not name; `data.json` carries the `name`, `id`, `labels`, the
  harness (`type`) and the folder the agent worked in (`work_dir`).
- **`<host_dir>/preserved/<agent_name>--<agent_id>/`** -- agents that were
  destroyed. mngr preserves their session transcripts and history file on destroy
  precisely so they stay recoverable, and names the agent in the archive's
  `manifest.json` (an archive from before the manifest has a `data.json`). They
  are listed with `is_preserved` and an `excluded_because`: the deleted-chats
  step copies the archives whole rather than recreating them, and one is
  recreated only when the user asks for it by name.
- **`<host_dir>/{agents,preserved}/*/claude_session_id_history`** -- the
  append-only `"<session_id> <source>"` log a SessionStart hook writes, oldest
  first, for a claude agent.
- **`<host_dir>/{agents,preserved}/*/codex_root_session`** -- the id of the
  rollout a codex agent resumes, which mngr records for it.

`<host_dir>` is `/home/user/.mngr`; `detect-layout` reports it.

Each agent comes back with its `harness`, the `account_id` the chat app bound it
to (its `account` label; empty for an agent on no account), and its `work_dir`.
An agent whose `data.json` is missing or unparseable comes back in `unreadable`
rather than being skipped silently -- a half-written state dir is worth mentioning,
not worth guessing about. An agent with **no** session file has no transcript to
adopt; recreating it produces an empty tab, so ask the user whether they want it
at all. Sessions are enumerated for claude and codex agents only; an agent on
another harness is listed with none.

## 2. Why the history file is load-bearing

An Imbue Studio chat agent's `CLAUDE_CONFIG_DIR` is the provider account it was created
on (`~/.minds/accounts/<id>/`), and every chat on the same account shares one
`projects/` tree with nothing but the session id to tell them apart. There is no
per-agent directory to read. `claude_session_id_history` is therefore the only
thing that says which sessions belonged to which agent.

Two consequences for a migration. Sessions are spread across as many `projects/`
trees as the user has accounts, so a sweep has to walk all of them -- and a chat
whose account was deleted has no tree at all, because deleting an account removes
its credentials (its transcripts are kept, but nothing points at them any more).

That tree is under the account's folder on a current source, and under the
*primary* agent's state dir on one from before accounts had folders of their own:

```
<home>/.minds/accounts/<account_id>/projects/<encoded-work-dir>/<session_id>.jsonl
<host_dir>/agents/<primary_agent_id>/plugin/claude/anthropic/projects/<encoded-work-dir>/<session_id>.jsonl
```

`resolve_agent_sessions` matches history ids to those files by filename stem,
preserving history order and dropping duplicates (a `/clear` or `/compact` appends
a new id). Order matters: with several `--adopt` flags, **every** named session is
copied in and the **last one** is resumed on startup -- so history order puts the
agent's most recent conversation in front of the user.

Ids in the history with no file on disk come back as `unresolved_session_ids`
(an aborted session, or one whose transcript was pruned). Report them; do not
treat their absence as meaning the agent had no history.

### Codex rollouts

Codex keeps each agent's transcripts in the agent's own codex home, date-nested:

```
<host_dir>/agents/<agent_id>/plugin/codex/home/sessions/YYYY/MM/DD/rollout-<timestamp>-<session_id>.jsonl
```

There is no shared tree to disambiguate, so a codex agent needs no history file:
`resolve_codex_session` picks the rollout named by the agent's
`codex_root_session` (the one mngr resumes), or the newest rollout when no root
is recorded, and reports a recorded root with no file the way an unresolved
claude id is reported. One rollout is adopted per codex agent.

### The encoded project directory

Claude Code files per-project data under `projects/<encoded-path>/`, where the
encoding keeps only ASCII alphanumerics and `-` and maps everything else to `-`.
So each work dir has a project dir of its own: `/home/user/workspace` is
`-home-user-workspace`, and a chat that worked in another folder is under that
folder's.

You do **not** re-encode by hand: `mngr create --adopt` re-files the adopted JSONL
under the *destination's* encoding as part of the create, and also fixes up the
resume pointer. The encoding matters for two things only -- **finding** the source
files (the enumeration globs `*/projects/*` rather than assuming a directory
name), and recognizing that a session copied in by plain `rsync` into the wrong
project dir would be invisible to Claude on resume. Always go through `--adopt`.

## Accounts

The chat app keeps one folder per signed-in provider account under
`<home>/.minds/accounts/`, plus an `index.json` naming them and the default for
new chats. A chat's sign-in lives in its account's folder, and so do a claude
chat's transcripts, so a recreated chat needs the same folder here; the
binding below points at it. Bring over the folders this workspace lacks; when
it has no `index.json` yet, the old one's comes too, and with it the old
workspace's default account:

```bash
rsync -a --ignore-existing -e "ssh -i /tmp/mind_key -p <port> -o StrictHostKeyChecking=no" \
    "<user>@<host>:<home>/.minds/accounts/" "$HOME/.minds/accounts/"
```

Then, whatever was here before, give every folder it brought its row, taken
from the old workspace's own index. An index already here (a sign-in made
while setting up the migration, say, even one since removed) is left as it was,
and an account folder the chat app has no row for is listed nowhere: the chat
app's next start removes it as an abandoned sign-in, with the session files of
every chat bound to it. A folder that already has its row is left alone.

```bash
rsync -a -e "ssh -i /tmp/mind_key -p <port> -o StrictHostKeyChecking=no" \
    "<user>@<host>:<home>/.minds/accounts/index.json" \
    data/.tasks/migrate-workspace/source-accounts-index.json
uv run --no-sync .agents/skills/migrate-workspace/python/migrate_workspace_skill/register_accounts.py \
    --source-index data/.tasks/migrate-workspace/source-accounts-index.json
```

It keeps each account's provider and the name the user gave it, and moves
neither this workspace's default nor the account new chats start on. Its
`source_default` is the old workspace's default: name it in your report, so
the lead can tell the user, who picks the default from the app's own account
list.

## 3. Stage the session files locally

`--adopt` resolves a **local** path, so the session files have to be here first.
Copy the whole set in one pass, keeping the source's tree, then hand the
directory to `recreate-agents`:

```bash
mkdir -p data/.tasks/migrate-workspace/sessions
rsync -a -e "ssh -i /tmp/mind_key -p <port> -o StrictHostKeyChecking=no" \
    --include='*/' --include='*.jsonl' --exclude='*' --prune-empty-dirs \
    "<user>@<host>:<host_dir>/agents/" data/.tasks/migrate-workspace/sessions/agents/
rsync -a -e "ssh -i /tmp/mind_key -p <port> -o StrictHostKeyChecking=no" \
    --include='*/' --include='*.jsonl' --exclude='*' --prune-empty-dirs \
    "<user>@<host>:<home>/.minds/accounts/" data/.tasks/migrate-workspace/sessions/accounts/
```

The tree is kept deliberately: `recreate-agents` finds each remote path's
basename anywhere under the staging dir (session ids are UUIDs, so basenames
cannot collide), and codex's adopt copies the `sessions/` tree above a rollout,
which a flattened copy would not have. A room's transcript is named
`events.jsonl` like every other agent's event logs, so it is found at its place
in the tree instead: `<host_dir>/agents/<id>/...` on the source is
`sessions/agents/<id>/...` here. Repeat the first command for
`<host_dir>/preserved/`, into `sessions/preserved/`, if any destroyed agent is
being brought over; a re-run re-syncs what is already there without harm.

## 4. Recreate, dormant

```bash
uv run --no-sync .agents/skills/migrate-workspace/python/migrate_workspace_skill/migrate_workspace.py recreate-agents \
    --agents-json data/.tasks/migrate-workspace/agents.json \
    --sessions-dir data/.tasks/migrate-workspace/sessions \
    --source-repo-root <repo_root>
```

Per agent it runs, then immediately `mngr stop <name>`:

```bash
mngr create <name> --id <fresh id> --type <harness> --template chat [--template <extra> ...] \
    --env MINDS_CHAT_ID=<fresh id> --no-connect --from :<work_dir> \
    --adopt <session-1.jsonl> [--adopt <session-2.jsonl> ...] \
    --label user_created=true [--label <source label> ...] [--label display_name=<title>] \
    [<account binding> --label account=<account_id>]
```

Each flag is doing a specific job:

- **`--type <harness>`** selects the harness the way the chat app does: the
  workspace defines no per-harness create template, so `--template claude` is
  not a thing. A claude agent comes back as claude, a codex agent as codex.
- **`--template chat`** is how the chat app creates a chat agent, so the
  recreated agent gets a tab and the user-facing output style. The template
  also runs it in place (`transfer = none`) rather than cutting a worktree,
  which would isolate it from the migrated tree. A custom coding agent (one
  with a `custom_source` label, which `launch-custom-agent` made) gets
  `--template custom --transfer none` in its place, as that skill creates it:
  the custom template points the agent's launch command at this workspace's
  checkout, which its own folder is not, and its create runs with
  `MNGR__ALLOW_SETTINGS_KEY_ASSIGNMENT_NARROWING=true`. The agent's
  `extra_templates` are stacked after either (see "Chats an app made").
- **`--from :<work_dir>`** names the folder the chat runs in, and is always
  passed. An agent that worked in the source's checkout gets this workspace's
  checkout (`--local-repo-root`, default `/home/user/workspace`). Without the
  flag, mngr would run the chat in the git root of wherever `recreate-agents`
  was run, and you run it from your own worktree, so every chat would land in
  your worktree and file its transcripts in the same folder as your own
  session's. A project-folder agent, one that worked in the user's own clones
  or worktrees, gets that folder. The data step has to have brought it over at
  the same path first (`recreate-agents` skips it and says so otherwise), and
  it stays the project-folder agent it was rather than becoming a chat in the
  workspace checkout.
- **`--adopt`** is repeatable; see the ordering note above.
- **`--label`** carries the source agent's labels, except the ones recreation
  sets itself (`display_name`, `account`, and `remote`, which mngr derives from
  this checkout's git remote), the ones that tie it to the old
  workspace (`chat_id` and `chat_seq`, its chat's membership by old ids;
  `is_primary`; `workspace`; `routine` and `automation`, whose runner makes its
  own agent here; `update_dispatch_attempt`; a background worker's `lead_agent`,
  `lead_agent_id` and `runtime_dir`; `archived_at`, which mngr set when a stop
  or handoff there retired the agent and cannot take off again), and
  `auto_open` and `assist`, which would have the chat app open the recreated
  chat on the user's screen.
  The creation label (`user_created` or `agent_created`) drives the OOM shedding
  bands -- a recreated worker chat should still be shed before a user chat -- and
  an agent that had neither defaults to `user_created=true` rather than being
  left unbanded. The others are what an app finds its chats by.
  `display_name` is the title the chat app shows the chat under. A chat renamed
  on a collision is titled to match its new name: `Main-2` is "Main 2".
- **The account binding** is the one the chat app gives a chat it creates
  (`system/apps/chat/imbue/chat/harnesses/account_binding.py`), and it has to
  ride the create, since mngr starts the agent before returning. Claude is bound
  through `--env CLAUDE_CONFIG_DIR=<accounts>/<account_id>`, the config dir
  mngr sources from the agent's env file. The adopted sessions are not re-filed
  there by that flag alone: this workspace runs claude without a per-agent
  config dir, and in that mode mngr files an adopted session under the
  `CLAUDE_CONFIG_DIR` of the process running the create -- yours, which names
  your own account's folder -- so `recreate-agents` runs each claude create
  with that variable set to the chat's account folder, and the sessions land
  where the recreated chat reads them. Codex is bound by an
  `--extra-provision-command` that repoints the `auth.json` link under the
  agent's own codex home at the account's copy, after provisioning and before
  the start. `--label
  account=<account_id>` is what the chat app reads to show which account the
  chat is on. An agent with no account label gets no binding and runs on this
  workspace's default account; the account folder has to be here first (the
  accounts step), or the agent is skipped with the reason.
- **`--id <fresh id>`.** `recreate-agents` mints a new id, never the source's: the
  source's may still be live on the old host, and two agents sharing an id is
  not a state mngr expects. It mints it itself, as the chat app does, so the
  chat's records are in place before the agent exists, and `MINDS_CHAT_ID`
  names the agent's chat in its environment, as the chat app's creates do.

**Stopping each one immediately is the point**, not an optimization. The tab
renders from the adopted JSONL whether or not a process is running, so a stopped
agent shows its full history and costs nothing; recreating a dozen old chats
*running* would flood the workspace with live Claude processes and OOM pressure.
The user revives any of them by sending a message. A room is the exception (see
"Chat rooms").

**The chat's records come with it.** The chat app keeps each chat's records (who
wrote each message, its naming, its autocompact and fast-mode settings) in
`data/.apps/chat/chats/<chat id>/`, and a chat's id is its first member's: for a
chat that only ever ran on one agent, that agent's id. The data step brought the
old folders over under the old ids, so before each create `recreate-agents`
copies the source agent's folder to the new agent's id, and removes the copy if
the create fails. A chat with a `record.json` (one that was handed off, a seeded
chat, whose first member is its seed, or one whose account switch had not
finished) names its agents there by their old ids, so its folder is left in
place for every one of its agents, and the ledger says so.

Every create is recorded in `data/.tasks/migrate-workspace/recreated-agents.jsonl`,
keyed by the **source** agent id, and a re-run skips what is already there. That is
what makes an interrupted pass -- or a deliberate second incremental pass -- safe to
repeat.

### Chats an app made

mngr records the labels an agent was created with but not its create
templates. A chat the chat app made needs only `chat`; one an app of the
user's made (an assistant app's own chat, say) was usually created with a
template of its own too, which gives it its role and system prompt, and the app
finds it again by a label of its own. `list-agents` reports each agent's
`role_labels`: the labels it carries that no chat create of this workspace sets.
For each agent you recreate (no `excluded_because`) with any, find what
creates it in the apps and skills you ported, from the label's key (`git grep
--untracked -n '<key>=' -- system/ .agents/skills/`: you commit them only in
`worker.md` Step 12) to the `mngr create` beside it, and write the templates
that create passes, other than `chat`, into the agent's `extra_templates` in
`agents.json` before running `recreate-agents`.
Such a template is the user's, defined in `.mngr/settings.toml`, so port it in
the settings step first; a create naming a template that is not here fails,
and the result says so. When nothing in the ported code creates it, leave
`extra_templates` empty and say so in your report: the chat comes back with its
labels on the chat template alone.

### Chat rooms

A room (harness `room`) has no session to adopt and runs on no account. Its whole
history is one file, `events/room/common_transcript/events.jsonl` under its state
dir, which `list-agents` reports as its one session file. `recreate-agents`
creates it the way the chat app creates a room
(`system/apps/chat/imbue/chat/agent_manager.py`): `--type room --transfer none
--start-on-boot` with no role template, with the workspace's create defaults
(the default account's label and environment) cleared, and the environment that
lets a create run with no account. A provision command copies the staged
transcript into the new room's state dir before its reader starts. The room is
left running: a message does not revive a stopped room, and its process only
reads its pane.

### Name collisions

An agent-name collision is cosmetic: an agent carries no wiring another agent
could conflict with. So `plan_agent_names` auto-suffixes (`<name>-2`, `<name>-3`)
and the rename is **reported**, not asked about. Apps, skills, and ports are the
opposite -- their wiring collides for real -- and the lead settled those with
the user before it dispatched you. The plan is keyed by source agent id, so two source agents that legitimately
share a name (a preserved agent whose name a later one reused) both get a distinct
name here rather than collapsing into one.

## 5. Why the primary agent is excluded

The source's `system-services` agent -- labelled `is_primary=true` -- is the one
agent never brought over. A workspace is *addressed by* its primary agent's id and
*discovered* via that `is_primary` label, so a second primary on this host makes
the workspace ambiguous to discovery. It is also not a chat: its window 0 is
`sleep infinity && claude`, and its real job is running bootstrap and the
background services, which this workspace's own primary already does. It usually
has no common transcript to migrate either.

`is_excluded_agent` matches it by label *and* by name, because a hand-made or
half-written `data.json` can be missing the label. Anything else -- chats, worktree
agents, `launch-task` workers, schedule agents -- comes over.
