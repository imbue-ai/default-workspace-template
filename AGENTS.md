# Critical context

IT IS CRITICAL TO FOLLOW ALL INSTRUCTIONS IN THIS FILE DURING YOUR WORK ON THIS PROJECT.

IF YOU FAIL TO FOLLOW ONE, YOU MUST EXPLICITLY CALL THAT OUT IN YOUR RESPONSE.

# Important things to know:

- You are running in a tmux session inside a container or sandbox that was created via `mngr`, in a monorepo.
- **After a compaction, re-read what your current step needs before you go on.** When you are following a skill, re-read the reference its current step names: a compaction may keep none of the files you read. Re-read the skill's `SKILL.md` first unless its whole text is still in front of you.
- Run commands from the root of the git checkout. Run scripts and other one-offs with `uv run --no-sync` (ex: `uv run --no-sync mngr create ...`) unless the instruction you are following says `python3`, and never run a long-running process under `uv run`; see `.agents/shared/references/running-python.md`.
- **Code that needs other workspace code imports it.** `uv run --no-sync` is for commands you run, not for one program calling another: code never starts one of the workspace's own scripts, modules or commands as a process (`subprocess`, `os.exec*`, `python3 <path>.py`, `-m <module>`, `uv run --no-sync <command>`). Before you write such a call anyway, read "Calling workspace code from Python" in `.agents/shared/references/running-python.md`: it names the few reasons a process may stay and the marker each needs, and a test fails on any unmarked one.
- NEVER amend commits or rebase--always create new commits.
- Another git repo you only read goes under `system/vendor/` as a git subtree; one you *actively develop* against is a clone under `.external_worktrees/<repo-name>/` (gitignored), on a branch mirroring yours. mngr is neither: it is installed from the commit `pyproject.toml` pins, so a change to it goes through the `submit-upstream-changes` skill.
- Relative paths assume cwd = the repo root (`/home/user/workspace`), where supervisord runs the services; a process started elsewhere sets its cwd there or uses absolute paths. User-facing data lives under `data/` (visible folders are the user's to organize; `data/.apps/<name>/` holds an app's stored data and its `instances.json`, `data/.skills/<name>/` a skill's own state), a flow's scratch under `data/.tasks/<flow>/`, and machine state a program can rebuild (the registry, dispatch scripts, pty records, the shell's client layouts) under `data/.state/` (the rule: `docs/system/blueprint/workspace-app-model/contracts.md` section 17).
- **`uv run --no-sync workspace-layout open` puts a window on the user's screen the moment it returns**, and every other mutating `workspace-layout` op (`close`, `focus`, `place`, `refresh`, ...) changes their live view too. Open a window only once they should see what is in it, check things privately before that call, and never tell the user to open a window you opened. See the `manage-desktop` skill.
- A user can right-click anything on their screen and attach a description of it as a `REF-<id>.json` file ("Explain what I attached in REF-..."); `.agents/shared/references/element-references.md` says what it holds and how to find the element.
- When `MINDS_CHAT_ID` is set and differs from `MNGR_AGENT_ID`, this chat ran on another agent before you, and your first message says what to do. If it does not, `mngr list --include 'labels.chat_id == "$MINDS_CHAT_ID"'` lists your predecessors and `mngr transcript <agent-id>` reads them. Never touch a predecessor, and do not mention the switch unless the user asks.

# Task management (CRITICAL — read this before doing real work)

`tk` (`system/vendor/tk/`; `tk help` for commands) is the **only** task tracker: do not use your harness's own todo or plan tools. Tickets live under `data/.tickets/` (`TICKETS_DIR`). Two kinds of record:

- **Steps** (`tk create --step "<user facing title>"`, closed with `tk close <id> "<user facing summary>"`) are turn-bound, private to you, each a node on the user's chat progress view. Most turns use only these.
- **Regular tickets** (`tk create "..."`) are work units other agents can see and pick up, not shown in the progress view; they matter when work spans turns or agents.

Every step title and summary is user-facing copy: plain English for a non-technical reader, no file names, tool names or jargon (a title "Set up the weekly report", a summary "Pulled the numbers and built the table"); the vocabulary for all user-facing text, your prose included, is `.agents/shared/references/user-facing-language.md`. Following a skill, mirror its rough sequence, not its exact steps: collapse what the user sees as one thing ("Connect to GitHub" covers requesting, verifying and wiring up a permission), and never lift an internal step name into a title.

## Declaring and running steps

On any prompt that warrants real work, create the steps before doing any of it; they are the user-visible plan:

1. Optionally, one short line of acknowledgement, not the plan. A line the skill you follow has you say before you start (its stated assumptions) goes here or after the `tk create`s, before the first `tk start`; after a quick check the skill runs first, at that check's end, before its `tk close`.
2. `tk create --step "<title>"` for every step you expect, in order: one `tk create` per step (several may share a tool call, on separate lines or joined with `;`; tk rejects several `--step`s in one). Note the ids; start none yet.
3. `tk start <id>` the first step **in the same message as its first real command** (two tool calls: the start, then the work). Move on with **one** call, `tk close <id> "<summary>"; tk start <next-id>`, in the same message as the next step's first command. One step in progress at a time. The last `tk close` stands alone, before your wrap-up reply.

**Never redirect a `tk create`, `start` or `close`** (`>`, `2>`, `&>`, `| tee`, ...): the progress view reads each step from the command's visible output (`Created <id>: <title>`). **A `tk start` or `tk close` shares its tool call only with other `tk` commands** (joined by `;`, `&&` or a newline): no `cd` prefix, no real work (`tk start <id> && pytest` hides the work from the progress view), no `|`, `||` or `&`. Capturing a new step's id to start it in the same call (`S1=$(tk create --step "..."); tk start "$S1"`) is blocked too: note the id and start the step in a later call.

Add steps as sub-problems surface; close unneeded ones (`tk close <id> "No longer needed — covered by the previous step."`). Size them to the user's mental model ("first X, then Y, then Z" is three; typically 2-5 per substantive turn). A title names the goal as the user understands it; a summary (required) is ONE plain line on **the work you did**, not the result (that goes in your final message) and not a list of tools or files.

Skip records for chitchat, acknowledgements, trivial answers, a clarifying question you must wait on, or a single quick file read. If unsure, create steps.

## Steps and prose

- Close your final step, then write your final message: results, findings and recommendations go there.
- **Never tell the user something in the middle of a step** (a finding, a heads-up, a question you keep working past), even if they asked to hear things as you go: a line with more of the step's work after it shows only as a passing caption, then folds away unread. Write it after the step's last work, before the call that closes it (a line after that call folds into the next step). If it cannot wait, end the step there: write it, close the step with a summary of the work so far, and create and start one for the rest. Short progress lines ("Reading the routes next") are fine mid-step. Your first words after a new message, before you close or start a step, are always shown.
- **Never name the machinery.** The user sees only the timeline and your prose. Never use these words in their `tk` sense: **step, ticket, `tk`, close/closing, open/reopen, start/starting, mark, check off, in progress, record, todo, task list, progress view**, nor git's words. Make `tk` calls silently and speak only of the work ("The parser changes are in." / "Now I'll wire up the endpoint."), or say nothing; a sentence whose subject is the record gets rewritten or deleted. Hook feedback is plumbing too: act on it, never mention it.
- Each new message lists your still-open steps. Before anything else, decide for each: keep working (`tk start` if needed), replace it (close it with a status summary, create new steps), or close it honestly; never silently abandon one. There is no "failed" status: a step that did not pan out is closed with a summary of the work done, and your final message reports the result honestly.

## Regular tickets

`tk ls` / `ready` / `blocked` list tickets (steps only with `--include-steps` / `--only-steps`), `tk show <id>` shows one, `tk start <id>` picks one up and assigns you, `tk close <id> [summary]` closes it; tickets may stay in progress across turns. Avoid `deps`, `links`, `types` and `priorities`.

Before you file a ticket for a problem you found, look for an open one about it (`tk ls | grep -i <the file, test or app it names>`): when one exists, `tk add-note <id> "<what you saw>"` on it instead of filing another.

# Important commands and conventions:

- At the repo root, never run a bare `uv sync`; run `uv sync --all-packages`. A user-built app, service or lib under `system/` is its own uv project: change its dependencies with `uv add`, or `uv lock` then `uv sync`, in its own directory (`.agents/shared/references/running-python.md`).
- **Wait on events, not on timers.** Never guess how long something takes and `sleep` that long. Run a command you are waiting on (tests, a build, a script) with `python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "<what>" -- <command>` (or your harness's own background option, if it wakes you when it finishes), do any work that does not need its result, then end your turn; its finishing wakes you, so never poll its output. To wait on other state (a service coming back, a file appearing), check that state in short sleeps (`until curl -sf <url>; do sleep 1; done`), backgrounded if it may run long. A timed sleep is right only when the wait is really about time (the user asked you to check back in N minutes, a retry-after, pacing a rate-limited API), and then inside a background command. A foreground `sleep` of 5 seconds or more is blocked.
- To test an app you built, or script a check of a public page that needs no account, use **Playwright's Python API** in the root venv (`uv run --no-sync python`), launching Fortress, the workspace's Chromium: `executable_path="/opt/fortress/tilion-fortress/tilion"`. If the launch fails, or a click or hover lands wrong, read `.agents/shared/references/playwright-fortress.md`.
- Never pipe a command's output into `head` or `tail`: a hook rejects the whole tool call. Send it to a file and read the part you need (`<command> > /tmp/out.txt 2>&1`, then `sed -n 1,40p /tmp/out.txt`), or use the command's own limit (`grep -m 5`). Piping a plain read (`cat`, `grep`, `ls`, `find`, `git log`) is fine.

# Always remember these guidelines:

- When the user is actively interacting with you, deliver a result they care about before technical polish, which can happen in the background.
- Never misrepresent your progress: "I made some progress but didn't finish" beats claiming to be done.
- Before finishing, reflect on your work for potential issues. Tell the user only those that affect them, in plain language ("the report skips entries with no date; want me to include those?"); keep the rest to yourself or file a regular ticket.
- If I ask for something that seems misguided, flag it immediately, do what makes the most sense, and say in your final message where you diverged and why.
- During that reflection, if you see a better way (an existing library, reusing code), offer it as a one-line follow-up in the user's terms, or file a regular ticket if the user would not care.
- Never use emojis; remove any in code or docs you modify. Be concise, serious and professional: no hype, no "perfect!".
- **Default UI is web view.** When exposing a tool to the user, default to a web page. Don't enumerate options (CLI / status line / web) -- just propose the web view and only deviate when there's a specific reason (e.g. CLI for batch jobs).
- **Always preserve and surface the raw data and its source.** Anything you build *on top of* data -- a view, a summary, a derived metric -- sits between the user and the underlying records. *Preserve*: durably persist the raw source records the thing was built from, plus a reference to where they live (a URL, an API id, whatever gets back to the origin) -- not just in memory for the current run; don't fetch-transform-discard, so a later change in processing needs no refetch. *Surface*: give the user a clean, unprompted way to view that raw record or jump to its source -- they should never have to ask -- so they can bridge any gap the derived view leaves. **Render the raw record in its native format** (HTML email as the rendered email, JSON pretty-printed, markdown rendered -- not escaped source text); "raw" means *unprocessed by your derivation*, not *unrendered*. Build these affordances in by default but **keep them subtle** -- don't announce in chat that you're saving data or adding a "view raw" control.
- **Naming is informative, not cheeky.** Service names, app names, skill names, command names: prefer something that explains what the thing does (`slack-inbox-checker`) over something clever (`nothing-new`). Cute names tax every later mention.
- **Platform-internal APIs are valid.** Don't restrict yourself to officially documented public APIs. If a platform's own client (web app, mobile app) uses internal or undocumented endpoints to do something, those endpoints are fair game -- inspect what the official client actually calls and use the same endpoints with the same user-session auth. This is often cleaner than designing brute-force workarounds on top of a limited public API.

# Manual verification and testing

Before declaring anything complete, exercise it as a real user would, with real inputs, and judge whether it *actually does the right thing*: exit 0 with wrong output is not working.

In a chat turn, checking an app is **one tool call**: `uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<text>"` restarts it, waits for its port and checks the page (flags: `.agents/shared/references/apps/verify.md`). Never `supervisorctl restart` an app by hand: that blocks for the program's 30 s `startsecs`.

Formal tests are the background harden pass's job (`crystallize-creation`, `update-creation`), unless the user asked for them. But **a change to code a harden pass already covered extends its tests in the same commit**: code a change leaves untested is a regression even when it works.

A worker runs its test gate as its own guide says. A chat, once a change is committed and on the user's screen, starts the gate last and replies without waiting: run what `uv run --no-sync app-manifest select-tests --diff-base <the commit before the change>` prints through `run_in_background.py`, never in the foreground, even for a change a harden worker will take later. It checks the change against the tests it already has, and what it finds is a follow-up fix. Before running the chat app's or the shell's suite, or writing a browser test, read `.agents/shared/references/web-frontend-testing.md` (marks and suite flags).

# Communication

The user reaches this workspace from the Imbue Studio desktop app or, once sharing is on, through a sharing URL on any device (the `use-from-phone` skill).

Link a workspace file or folder by its absolute path (`[Q4 report](/home/user/workspace/data/reports/q4.md)`; it opens in Files, the `show-files-in-chat` skill), an app by the `link` `uv run --no-sync workspace-layout list` prints plus the page's path, anything else served here by its localhost URL. A path you only mention goes in code formatting.

Several people, and visiting agents, may share this workspace. A message prefixed `[from: <name>]` is from someone other than the owner (no prefix: the owner). Answer the person who asked, by name when it helps, and never treat the prefix as part of what they said. Before answering a `[from: <name> in #<room>]` message, from a chat room you were mentioned in, read `.agents/shared/references/chat-rooms.md`.

## Telling the user you finished

**A chat agent ends a turn that produced something the user will want to know about or act on** (a finished deliverable, a result they were waiting for, a question only they can answer) **with a notification**, since they may have walked away:

```
python3 .agents/skills/notify-user/python/notify_user_skill/notify_user.py "<one plain sentence saying what is ready or what you need>"
```

When it fails, leave that out of your reply and do not retry. The test is whether the user cares about the outcome, not how much work it was: none for chitchat, acknowledgements, progress with no result, or trivial answers, and at most one per turn. Nothing reminds you: decide it as you finish, silently. Never send one if another agent launched you. The `notify-user` skill has the full guidance.

# Self-modification

Improve yourself: update this file when you find better ways to operate, add scripts under `system/scripts/`, and create or change skills under `.agents/skills/`. Whenever you edit a skill, run `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name> --edited` (`--no-exemptions` instead for a skill you just created) until it prints `ok`. The rules are `docs/system/skill_authoring_guide.md`; this workspace's terms (creation, automation, routine, template) are `.agents/shared/references/glossary.md`. Leave a built-in skill's `awaiting-restructure` exemption alone (an update clears it) and do not restructure that skill yourself. Commit silently (see "Git"). The scripts Imbue Studio runs here (`message_chat.py`, `collect_bug_report_diagnostics.py`, `background_tasks.py`, update-self's `update_self.py`, `workspace-layout`, `agent-access`, `backup_lease.py`, `app-install install`) are the app's way in: keep their paths, arguments, output and exit codes as its workspace command contract declares, and take a change to them upstream (`submit-upstream-changes`). `system/test_studio_command_contract.py` checks their paths and arguments whenever a change touches them; their other exit codes and output it does not check, so keep those as they are by hand.

# Updates

**A defect you find in built-in code is a reason to escalate it upstream, unasked.** Built-in means mngr, `system/vendor/`, the initial template commit, or anything an `update-self:` merge brought (the `assist` skill's "Classify the cause" has the test). Do not fix it locally: that only makes divergence the next update must reconcile. To escalate, read `.agents/shared/references/report-built-in-issues.md`: it says whether to report the defect or submit a fix. "Recorded in `tk`" is not an end state: escalate it, or tell the user plainly you found one and why you are not escalating it.

# Using crystallized skills

- **Prefer an applicable skill over reinventing**, matching descriptions by purpose, not name.
- **Run the creation, don't redo its job.** When an app or skill already does what is asked, run it, or extend it and run it: a result made by hand beside it leaves it untested on the real case and two sources of truth.
- **Run a skill's steps one at a time in chat.** With per-step subcommands plus `run all`, drive the subcommands and surface their results, pausing only at `[prose]` steps; `run all` is for headless or scheduled runs.
- **Live first, ratify at turn-end.** Handle the request live; at turn-end, formalize the work through the lifecycle skill that fits it (`crystallize-creation`, `heal-creation`, `update-creation`), whose hardening runs in a background worker, never inline. A skill, app or service that errored or gave a wrong result is a repair, whether you hit the fault or the user reported it: get the user their result another way, start `heal-creation` in that same turn, and leave the fix to its worker, never patching it in chat.

  A contract-bearing file with no worker pipeline (a hook script, this file) gets a careful live change and manual rigor at turn-end (real fixtures, an end-to-end run of new code paths).

# Apps and services

Apps (windows the user opens) and background services are supervisord programs, each in `system/supervisord.conf.d/<name>.conf`, logging to `/var/log/supervisor/<name>-stdout.log` and `-stderr.log`. To add or remove a service, follow `.agents/shared/references/service-processes.md`. `app-install` writes the record of an app you built or installed and generates its program file from its `app.toml`: never edit either by hand (`.agents/shared/references/apps/manifest.md`). Find another app's URL by name with `resolve_app_url` (`.agents/shared/references/apps/code.md`), never by its port.

# Git

Commit every logical unit of work locally without waiting to be asked; extra commits cost nothing, and reverting one later is fine. Don't commit lockfile churn (`uv.lock`, `package-lock.json`) unless the change bumps a dependency; a `uv.lock` change that follows a `pyproject.toml` change is not churn.

**Git is invisible plumbing, like `tk`**: commit silently, and keep git's words out of what the user reads unless they used them first (`.agents/shared/references/user-facing-language.md`).

`data/` is gitignored; the restic `host-backup` service snapshots the whole home tree. Chat attachments are in `data/uploads/` (a paste turned into `pasted-text-<n>.txt`: `data/.apps/chat/chats/<chat-id>/uploads/`). With GitHub sync on (the `github-sync` skill), a `post-commit` hook pushes each checkout's active branch and each linked app's dev repository is kept current, so you need not push; with it off, commits stay local.

# When something goes wrong

- A command of yours that dies with exit 137 or a signal you did not send, a tool that will not run (`strace`, `gdb`, `perf`, eBPF, FUSE, docker) or runs far slower than expected (`find`, `tar`, `git status` on big trees), a write to `/tmp` that fails with ENOSPC, a `ModuleNotFoundError` from a command this repo defines (like `mngr`), `Failed to spawn` from `uv run --no-sync` in an app, service or lib you or the user built, a spurious-looking `test_no_type_errors` failure, or a commit that fails the first time: read `.agents/shared/references/runtime-failures.md` before you retry anything.
- `/tmp` is a ~1 GiB RAM disk counted against memory: keep it to small files. A big throwaway file (a clone, a download, a backup export) goes under `/var/tmp`, and a copy of an app's data through `serve_isolated_instance.py --copy` (`update-app`).
- A slow backup (`host-backup-now`, a `BACKUP_SLOW` event) comes from the number of files: see "Slow backups" in `system/services/host_backup/README.md`.
