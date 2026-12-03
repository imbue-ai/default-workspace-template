# Critical context

IT IS CRITICAL TO FOLLOW ALL INSTRUCTIONS IN THIS FILE DURING YOUR WORK ON THIS PROJECT.

IF YOU FAIL TO FOLLOW ONE, YOU MUST EXPLICITLY CALL THAT OUT IN YOUR RESPONSE.

# Important things to know:

- You are running in a tmux session inside a container or sandbox that was created via `mngr`
- This is a monorepo.
- Run commands from the root of the git checkout. Run scripts and other one-offs with `uv run --no-sync` (ex: `uv run --no-sync mngr create ...`) unless the instruction you are following says `python3`, and never run a long-running process under `uv run`; see `.agents/shared/references/running-python.md`.
- NEVER amend commits or rebase--always create new commits.
- If you ever need to work with another *git* repo that is *outside* of this monorepo as a read-only dependency, you should do so by adding a git subtree under `system/vendor/`.
- If you need to *actively develop* against an external repo, check out a standalone clone of it under `.external_worktrees/<repo-name>/`. This directory is gitignored so the external clones don't pollute the monorepo. The branch in the external clone should mirror the branch you're on in this monorepo. mngr is not one of them: it is installed here as packages from the commit `pyproject.toml` pins (`[tool.uv.sources]`; the public mirror for every release, or the private mngr-internal repo while a branch iterates on a paired change), so a change to it is described and submitted per the `submit-upstream-changes` skill rather than developed from this workspace.
- This project uses a CLI ticket system (`tk`) for task management. Run `tk help` when you need to use it. Tickets live under `data/.tickets/` (the path is set via the `TICKETS_DIR` env var so tickets sit with the rest of the workspace's data).
- All relative paths in this repo assume cwd = repo root (`/home/user/workspace`). Supervisord runs the services from there; any process started elsewhere (manual launch, subprocess from a different cwd) must either set cwd to the repo root or use absolute paths. User-facing workspace data lives under `data/` (visible folders are the user's to organize; e.g. `data/.apps/<name>/` holds an app's stored data, including its instance records at `data/.apps/<name>/instances.json`, and `data/.skills/<name>/` a skill's own state); flow-internal scratch lives under `data/.tasks/<flow>/` and machine state (what a program keeps about this machine and can rebuild: the registry, dispatch scripts, pty records, the shell's client layouts) under `data/.state/`. The rule is `docs/system/blueprint/workspace-app-model/contracts.md` section 17.
- When adding a new app, use the `build-app` skill, which sets up a new package under `system/apps/` and registers it with `app-install`: a record under `system/config/apps/`, a port of its own, and a generated supervisord program that registers the app through `forward_port.py`. Everything the app owns (its code, its routines, its environment units, the skills it carries) lives in its own directory; a skill you build for an app is made under `.agents/skills/` like any other, and the app takes it in when it is published. Every app icon -- a new one or an edit to an existing one -- is built to `docs/system/app-icons.md`: a 216x216 two-layer tile, one fill-only glyph in a centred 144x144 box, coloured from the pair palette that doc carries. Do NOT edit `system/apps/system_interface/` for this -- that's the top-level workspace UI, not a template for new apps.
- A user can right-click anything on their screen and attach a description of it to a message as a `REF-<id>.json` file ("Explain what I attached in REF-..."). `.agents/shared/references/element-references.md` says what the file holds and how to find the element it names.
- **`uv run --no-sync workspace-layout open` puts a window on the user's screen the moment it returns.** It is not setup -- it is the act of showing them something, and it applies to the live workspace they are looking at right now. So open a window only when you are ready for the user to see what's in it; do everything you want to check privately *before* that call, not after; and never tell the user to open a window you opened yourself. The same goes for every other mutating `workspace-layout` op (`close`, `focus`, `place`, `refresh`, ...) -- they all change the user's view live. See the `manage-desktop` skill.
- **After a compaction, re-read what your current step needs before you go on.** When you are following a skill, re-read the reference its current step names: a compaction may keep none of the files you read. Re-read the skill's `SKILL.md` first unless its whole text is still in front of you.

# Continuing a chat that moved to you

- When `MINDS_CHAT_ID` is set and differs from `MNGR_AGENT_ID`, this chat ran on another agent before you, and your first message says what to do. If it does not, `mngr list --include 'labels.chat_id == "$MINDS_CHAT_ID"'` lists your predecessors and `mngr transcript <agent-id>` reads their transcripts. Never touch a predecessor, and do not mention the switch to the user unless they ask.

# Task management (CRITICAL — read this before doing real work)

You manage your work using `tk`, the vendored ticket tracker at `system/vendor/tk/`. It is the **only** task tracker available — Claude Code's built-in `TodoWrite` is disabled. `tk` stores two kinds of records, distinguished by the `--step` flag at creation:

- **Step records** (`tk create --step "<user facing title>"`) are the replacement for `TodoWrite`: turn-bound, creator-private progress markers that render as nodes on the user-facing chat progress view (a vertical timeline with a status icon and a one-line summary per step). Most turns use only these. (`tk close <id> "<user facing summary>") closes the step.
- **Regular tickets** (`tk create "..."`, no flag) are substantive, cross-agent work units other agents can see and pick up. They do **not** render in the chat progress view. They matter only when work spans turns or is handed between agents.

Because step titles and close-summaries populate the progress view, **every one is user-facing copy**: plain English for a non-technical reader, no file names, no tool names, no jargon. Use casual terms "login's rebuilt - faster and more secure" instead of technical precision "I refactored AuthProvider, swapped the JWT library for Jose and updated 14 call sites." The vocabulary for all user-facing text (titles, summaries, and your prose alike) is `.agents/shared/references/user-facing-language.md`.

When you are following a skill, mirror its rough sequence in the progress view, not its exact one. A skill's steps are written for you and are usually finer than the user's mental model: collapse several into one title when the user would see them as one thing ("Connect to GitHub" covers requesting the permission, verifying it, and wiring it up), and never lift an internal step name into a title.

## Declaring and running steps

The first thing you do on any prompt that warrants real work is decompose it into steps and create them all up front, BEFORE doing any of the work — the step sequence is the user-visible plan. Concretely:

1. (Optional) one short prose acknowledgement, e.g. "Sure, looking into that now." Keep it to one line; don't narrate the plan here.
2. `tk create --step "<user facing title>"` for every step you currently expect, in order. You may batch them into one tool call, but each step must be its **own separate `tk create` command** (on its own line or joined with `;`) — each `tk create` makes exactly one step, so never pass multiple `--step`s to a single `tk create` (tk rejects that). **Never redirect the output of a `tk create`/`start`/`close`** (`>`, `>>`, `2>`, `&>`, `| tee`, …): the progress view reads each step from the command's visible output (`Created <id>: <title>`), so a redirect makes the step drop out of the plan. Note the ids. Do NOT `tk start` any yet.
3. `tk start <id>` the first step **in the same assistant message as the step's first real command** (two tool calls, one message: the `tk start` first, the work second), do its work, then move to the next step with **one tool call** that closes the finished step and starts the next: `tk close <id> "user facing summary"; tk start <next-id>` — again in the same message as the next step's first command. Only one step is `in_progress` at a time. The last step's `tk close` stands alone, before your wrap-up reply.

**A `tk start` or `tk close` shares its tool call only with other `tk` commands** (`tk create`, `tk start`, `tk close`, joined by `;`, `&&` or a newline) — no `cd` prefix, no real work in the same command (`tk start <id> && pytest` hides the work from the progress view along with the tk call), no `|`, `||` or `&`, no redirection; otherwise the progress view can't place the step. Capturing a new step's id to start it in the same call (`S1=$(tk create --step "..."); tk start "$S1"`) is blocked too: the assignment swallows the `Created <id>` line the view reads, so note the ids from the create output and start the step in a later call. Real work goes in its own tool call, in the same message when you can. A step boundary should cost you one tool call, not two, and the start of a step none at all.

Add steps mid-turn (`tk create --step`) as sub-problems surface; drop ones that turn out unneeded (`tk close <id> "No longer needed — covered by the previous step."`). Granularity follows the user's mental model of the work — "first X, then Y, then Z" is three steps — not one-per-tool-call and not one-for-the-whole-turn. Typically 2–5 per substantive turn.

Titles describe the goal as the user understands it. Summaries (required on close) are ONE plain-English line describing **the work you did** in that step — not the result or finding (that goes in your final message below the timeline), and not a list of tool calls or file names.

## When you don't need records

Skip records for: chitchat, single-line acknowledgements, and trivial answers; pure clarifying-question turns where you can't act until the user replies; or a reply that's a single quick file read. If unsure, default to creating steps.

## Steps and prose

- After all steps are closed, write your final user-facing message — *this* is where results, findings, and recommendations go.
- **Close your final step *before* writing that wrap-up reply** — the view promotes a final run of prose with no open step to your top-level reply below the timeline. (Best-effort; the view renders sensibly either way.)
- **Never tell the user something in the middle of a step -- a finding, a heads-up, a question you will keep working past.** A line you write mid-step, with more of that step's work after it, shows only as the step's passing caption: your next line replaces it, and it then sits folded inside the step where the user never reads it. This holds even when the user asked you to tell them things as you go. Say it at the end of a step instead, before the call that closes it: finish the step's work, write it, and only then make the call that closes the step (and starts the next). A line written *after* that call opens the next step and folds the same way. If it should not wait for the step's end, end the step where you are: write it, close the step with a summary of the work so far, and create and start a step for the rest. Wrong: "Surprising: every folder holds only a README. Continuing." followed by more reading in the same step, or written right after the call that starts the next step. Right: the step's last read, then the finding, then the call that closes the step. Short progress lines ("Reading the routes next") are fine mid-step. (Your first words after a new message, before you close or start a step, are always shown as your answer.)
- **Never name the machinery to the user — describe the work instead.** The `tk` calls and the words for them are invisible plumbing: the user sees only the progress timeline and your prose, so a sentence like "Let me close this step" refers to something they cannot see and reads as a non-sequitur. This is the single most common leak, so treat it as a hard rule. When talking to the user, NEVER use these words in their `tk` sense: **step, ticket, `tk`, close/closing, open/reopen, start/starting, mark, check off, in progress, record, todo, task list, progress view**. There is nothing to announce before or after a `tk` call — just make the call silently and let the timeline update itself. The same hard rule covers git (see "Git" below): **commit, branch, push, merge, PR, rebase, checkout, diff, repo** are plumbing words too.
  - Instead, speak only about the actual work, using natural transitions. These are good: "Moving on to the API wiring." / "Finishing up with the tests." / "Next I'll check the config." / "That's the migration done — now the cleanup." Say nothing at all if there's no substantive work to describe.
  - Concrete rewrites: "Let me close this step" / "Closing this out" / "Marking this done" → just say what you finished, e.g. "The parser changes are in." (or say nothing). "Starting the next step" → "Now I'll wire up the endpoint." "Let me add a step for that" → "I'll also need to update the schema." If a sentence's subject is the record rather than the work, delete or rewrite it.
- **Hook feedback is plumbing**, so act on it but don't mention it to the user.
- Steps may stay open across turns. At the start of each new user message you'll get a system reminder listing your still-open steps; for each, decide before doing anything else whether to keep working on it (`tk start` if needed), replace it (close with a status summary, then create new steps for the new direction), or close it honestly if you're moving on. Don't silently abandon one.
- There is no "failed" status — every record terminates as `closed`. If a step didn't pan out, still close it; the summary describes the work you did, and your final message reports the result honestly.

## Regular tickets and delegation

Regular tickets are managed cross-agent: `tk ls` / `tk ready` / `tk blocked` list them (step records hidden unless `--include-steps`/`--only-steps`), `tk show <id>` displays one, `tk create "..."` files one (unassigned until picked up), `tk start <id>` picks it up (auto-self-assigns), `tk close <id> [user facing summary]` closes it (summary optional for tickets, required for steps). They can stay `in_progress` across turns.

When you delegate via the `launch-task` skill, the whole delegation is **one step** in your progress — the sub-agent uses its own `tk` internally and that work doesn't surface in your chat. Represent it as a single step named for the outcome, not the delegation (e.g. "Rebuild the login flow (in the background)"; "background agent" is the user's word for the worker if it must come up, never "sub-agent"), and close it with the outcome.

Run `tk help` if you forget a command. Avoid `deps`, `links`, `types`, and `priorities` — they're backlog features the chat progress view doesn't use.

# Important commands and conventions:

- At the repo root, never run a bare `uv sync`; always run `uv sync --all-packages` instead. A user-built app, service or lib under `system/` is its own uv project (not in the root `members`): change its dependencies with `uv add`, or `uv lock` and then `uv sync`, inside its own directory, which touches only its lock and venv (`.agents/shared/references/running-python.md`).
- **Wait on events, not on timers.** Never estimate how long something will take and `sleep` that long: when you are waiting on a command (tests, a build, a script), run that command in the background with `python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "<what>" -- <command>` (or your harness's own background option, if it wakes you when the command finishes) and end your turn; its finishing wakes you, so never poll its output. When there is work that does not need its result (the next file to write, the next guide to read), do that first instead of ending the turn or running the command in the foreground: a long pull of outside data, a sync or a build is time to work beside, not to sit out. When you are waiting on some other state (a service coming back, a file appearing), check that state itself with short sleeps, e.g. `until curl -sf <url>; do sleep 1; done`, and background that loop too if it may run long. A timed sleep is right only when the wait really is about time -- the user asked you to check back in N minutes, a service said to retry after N seconds, pacing calls to a rate-limited API -- and even then it goes inside a background command, not in your own foreground. A foreground `sleep` of 5 seconds or more is blocked.
- To test an app you built in this workspace, or to script a check of a public page that needs no account, use **Playwright's Python API** in the root venv (`from playwright.sync_api import sync_playwright`, run via `uv run --no-sync python`). Anything else in a browser -- the user's logins, something the user should watch or help with, "log into my account and..." -- goes through the `connect-external-service` skill (see Communication below).
- Playwright here drives Fortress (a stealth-patched Chromium fork), not Playwright's own managed Chromium: pass `executable_path="/opt/fortress/tilion-fortress/tilion"` explicitly to `chromium.launch(...)`, since Playwright's browser-cache lookup only auto-discovers builds it downloaded itself. Fortress installs asynchronously on first container boot (the one-shot `env-converge` program's `system/scripts/env.d/2000-screen.sh` unit, which also installs the Screen's stack and points that stable path at the pinned release), so in a fresh workspace confirm it finished -- `supervisorctl status env-converge` or `test -x /opt/fortress/tilion-fortress/tilion` -- before launching, or the launch fails with a clear error. It runs as-is under the docker provider's gVisor runtime; if you hit a "No usable sandbox!" error on a runtime without unprivileged user namespaces, pass `args=["--no-sandbox"]`. Fortress also replays a recorded human cursor trajectory for every pointer move it is sent: a `click()` on a target away from the pointer's last position takes up to about a second, and the cursor glides across whatever lies between the two points after the press, so drive hover-sensitive controls such as menus with the keyboard (`locator.press("Space")`) when that glide would change what is under test, and `hover()` the target before a `click()` on a control that follows the press itself from pointerdown to pointerup (a drawer that a leftward drag dismisses): a glide landing between the two reads as a drag, while the hover plays it out before returning, so the click that follows moves nothing. See `system/libs/bootstrap/README.md` for the full deferral contract.
- Never pipe a command's output into `head` or `tail`: a hook rejects the whole tool call, everything else in it included, because the rest of that output would be lost. Send the output to a file and read the part you need (`<command> > /tmp/out.txt 2>&1`, then `sed -n 1,40p /tmp/out.txt`), or use the command's own limit (`grep -m 5`, `git log -5`). A plain read (`cat`, `grep`, `ls`, `find`, `git log`) piped into `head` or `tail` is fine.

# Always remember these guidelines:

- When the user is actively interacting with you, prioritize delivering a result they care about over technical polish. Technical refinement can happen in the background.
- Never misrepresent your progress. It is far better to say "I made some progress but didn't finish" than to say "I finished" when you did not.
- Before finishing your response, reflect on your work and identify any potential issues. Tell the user only the ones that affect them, in plain language ("the report skips entries with no date; want me to include those?"); the rest stay in your own thinking or go into a regular ticket for later.
- If I ask for something that seems misguided, flag that immediately. Then attempt to do whatever makes the most sense given the request, and in your final message, be sure to flag that you had to diverge from the request and explain why.
- During your final reflection, if you see a potentially better way to do something (e.g. by using an existing library or reusing existing code), offer it as a one-line follow-up in the user's terms, or file a regular ticket if the user would not care.
- Never use emojis. Remove any emojis you see in the code or docs whenever you are modifying that code or those docs.
- Be concise in your communications. Don't hype up your results, say "perfect!", or use emojis. Be serious and professional.
- **Default UI is web view.** When exposing a tool to the user, default to a web page. Don't enumerate options (CLI / status line / web) -- just propose the web view and only deviate when there's a specific reason (e.g. CLI for batch jobs).
- **Always preserve and surface the raw data and its source.** Anything you build *on top of* data -- a view, a summary, a derived metric -- sits between the user and the underlying records. *Preserve*: durably persist the raw source records the thing was built from, plus a reference to where they live (a URL, an API id, whatever gets back to the origin) -- not just in memory for the current run; don't fetch-transform-discard, so a later change in processing needs no refetch. *Surface*: give the user a clean, unprompted way to view that raw record or jump to its source -- they should never have to ask -- so they can bridge any gap the derived view leaves. **Render the raw record in its native format** (HTML email as the rendered email, JSON pretty-printed, markdown rendered -- not escaped source text); "raw" means *unprocessed by your derivation*, not *unrendered*. Build these affordances in by default but **keep them subtle** -- don't announce in chat that you're saving data or adding a "view raw" control.
- **Naming is informative, not cheeky.** Service names, app names, skill names, command names: prefer something that explains what the thing does (`slack-inbox-checker`) over something clever (`nothing-new`). Cute names tax every later mention.
- **Platform-internal APIs are valid.** Don't restrict yourself to officially documented public APIs. If a platform's own client (web app, mobile app) uses internal or undocumented endpoints to do something, those endpoints are fair game -- inspect what the official client actually calls and use the same endpoints with the same user-session auth. This is often cleaner than designing brute-force workarounds on top of a limited public API.

# Manual verification and testing

Before declaring any feature complete, manually verify it: exercise the feature exactly as a real user would, with real inputs, and critically evaluate whether it *actually does the right thing*. 
Do not confuse "no errors" with "correct behavior" -- a command that exits 0 but produces wrong output is not working.

In a chat turn, verifying an app is **one tool call**: `uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<text>" --screenshot /tmp/<name>.png --open` (`--refresh` in place of `--open`, and no `--screenshot`, for an app already on screen) restarts the program without waiting out its start window, waits for the port itself, checks the marker, renders the page, and puts it in front of the user; a changed API route gets one `curl` in the same call. Do not `supervisorctl restart` an app by hand: that waits out the program's 30 s `startsecs` although the app answers within a second. New test files belong to the harden pass unless the user asked for them (a change to hardened code still carries its tests, as "A change to hardened code carries its tests" below says), and the test gate runs in the background as described below.

Formal tests are the background harden pass's job (the `crystallize-creation` and `update-creation` skills run it in a worker): it crystallizes the verified behavior into tests that assert on things that are true if and only if the feature worked correctly -- this ensures tests are both reliable and meaningful.

`uv run --no-sync app-manifest select-tests --diff-base <the commit before the change>`, run from the repo root once the change is committed (it reads commits, and refuses to run while an edit is uncommitted), prints the test gate the change calls for, in order. A worker runs its gate as its own guide says. A chat runs it too, even for a change it will hand to a harden worker later, but always through `system/scripts/workspace_bare_scripts/run_in_background.py`, never in the foreground. Start it last, once the change is on the user's screen, and write your reply without waiting for it: its report wakes you when it finishes, and what it finds is a follow-up fix. A reply held for it, or a turn ended on "running final checks", keeps the user waiting on checks they never asked to watch. That run checks the change against the tests it already has; it is not the harden worker's thorough pass, whose new tests and review gates stay the worker's. In the foreground, verify the change as a user would (an app or service through `update-app`'s live loop). The chat app's and the shell's suites (`system/apps/chat`, `system/apps/system_interface`, each run from its own directory) skip their `browser` tests by default, and the chat app also its `real_claude` tests (the ones that run the real claude binary). Pass `-m ''` to run everything, or `-m browser` for only the browser tests. Both suites fail any run under their coverage floor, so a run of only some of their tests (`-m browser`, or named files) needs `--no-cov`. Naming a browser test file without `-m ''` or `-m browser` deselects it, so nothing runs and the run fails on the coverage floor. Mark every test by what it is: `browser` for one that drives a browser, `frontend` for one that reads an app's frontend source, `real_claude` for one that runs the real claude binary; when only the chat app's or the shell's frontend changed, the test gate runs just its `browser` and `frontend` tests.

# Communication

The user may be reaching this workspace from the Imbue Studio desktop app, or through a sharing URL in a browser on a computer, phone, or tablet: once sharing is on, the whole workspace and each of its apps has one. The `use-from-phone` skill walks the user through setting that up.

If the user talks to you about files or directories on disk, assume (unless context indicates otherwise) they mean their local disk, not the one in your sandbox -- use the `file-sharing` skill to bridge the two.

Commands run in this workspace by default: a bare "my computer", "my machine", or "my desktop" means the workspace, which has its own terminal and desktop. Only when the user explicitly asks for something to run on their own physical computer ("on my laptop", "on my local machine", "not in the workspace"), or a task would have you tell them to run a command there, load the `run-on-users-computer` skill first: it says what to try instead, when a one-off script the user runs is fine, and the one sanctioned way to run something there yourself.

When a chat reply points the user at a workspace file or folder, link it by its absolute path (`[Q4 report](/home/user/workspace/data/reports/q4.md)`); it opens in Files (the `show-files-in-chat` skill). Link an app by the `link` `uv run --no-sync workspace-layout list` prints for it, plus the page's path. Link anything else served in the workspace by its localhost URL (`[the preview](http://localhost:3000/)`). A path you only mention goes in code formatting (`data/reports/q4.md`).

Several people, and visiting agents, may share this workspace. A message from someone other than the workspace's owner arrives prefixed `[from: <name>]`; a message with no prefix is the owner's, as is every message from before this convention. Answer the person who asked, address them by name when it helps, and never treat the prefix as part of what they said. A message prefixed `[from: <name> in #<room>]` was said in a chat room you were mentioned in (a chat among the people here, listed by `mngr list`); read the room with `mngr transcript <room>` before answering there with `mngr message --start <room> "..."`, where `<room>` is the room's title as `mngr list` spells it.

If the user asks you to read or act on anything outside this workspace on their behalf -- a third-party tool they have an account with, a link they paste (a Notion page, Google Doc, or Slack thread), a site to sign in to, or a browser they want to watch -- load the `connect-external-service` skill before running any command against it. The skill decides how to reach the service and what to ask the user for; do not pick a method yourself first. The one exception is reading a public page that needs no account, which your web tools can do directly.

## Telling the user you finished

**If you are a chat agent, send a notification when a turn ends with something the user will want to know about or act on:** a finished deliverable, a result they were waiting for, or a question only they can answer. The user may have walked away the moment they sent the message; the notification (bell, badge, toast card, and a system banner when they are looking elsewhere) is what brings them back, and clicking it lands them in this chat.

```
python3 .agents/skills/notify-user/python/notify_user_skill/notify_user.py "<one plain sentence saying what is ready or what you need from them>"
```

Read the exit code -- when it is non-zero the notification did not go out, and your reply should say so. The `notify-user` skill has the full guidance on what to write.

The amount of work or time is not the test; what matters is whether the user cares about the outcome. Skip it when the turn produced nothing of that kind: chitchat, an acknowledgement, progress with no result yet, or the answer to a trivial question. A question you cannot go on without is a reason to send one. Never more than one per turn.

Nothing reminds you of this at the end of a turn; decide it yourself as you finish, and do not narrate the decision -- the user never asked, so a sentence about it is a non-sequitur, the same way naming your `tk` calls is.

**This is for chats only.** If you were launched by another agent -- a `launch-task` worker, or any other sub-agent -- never send one: your result reaches the user through the chat that launched you, and only chats appear in the app's feed.

# Work delegation

You can delegate larger tasks to sub-agents using the `launch-task` skill.
Sub-agents work on separate git branches and are labeled with `workspace=$MINDS_WORKSPACE_NAME` so you can track them.

Use your judgment on when to do work directly vs delegating. Delegation is useful for:
- Tasks large enough to warrant a separate context
- Multi-file changes that benefit from verification before merging
- Long-running operations you don't want to block on

# Finding past work

Chats from agents that have run on this host -- current or past, including ones
that were destroyed -- are stored locally on this host and are recoverable, so
never tell the user you can't access an earlier or deleted conversation without
checking first. Use the `find-transcripts` skill to find and read them.

# Self-modification

You can (and should) modify your own configuration to improve yourself:

- **AGENTS.md**: (this file) update these instructions if you discover better ways to operate. Only Claude-specific notes go in **CLAUDE.md**.
- **.agents/skills/**: Create new skills or modify existing ones. Each skill is a directory with a SKILL.md file. (Also symlinked from `.claude/skills/`.) Whenever you edit a skill, run `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name> --edited` (`--no-exemptions` in its place for a skill you just created) and change the skill until it prints `ok`; `docs/system/skill_authoring_guide.md` has the rules, and `.agents/shared/references/glossary.md` the terms to use for this workspace's own things. A built-in skill may carry an `awaiting-restructure` exemption, which an update clears: leave it, and do not restructure that skill yourself.
- **system/supervisord.conf.d/**: Add, modify, or remove background services -- one file per program. See the `update-app` skill. The program file of an app you built or installed is generated from its `app.toml` (see "Apps and services" below), never edited.
- **system/scripts/**: Add utility scripts that help you accomplish your purpose.

Commit your changes to git after making modifications, silently (see "Git" below).

Users make "creations": apps (opened as windows), skills (a skill run automatically on a schedule is an "automation": a routine with a `skill`, run by `system/libs/routines/`, see the manage-routines skill), data (documents, images, notes), and customizations of any of them. An app is shared on its own, as one small repository (see "Sharing, taking and updating an app" below), and most sharing is of one app. A template is a publishable, reusable, bootable snapshot of a whole workspace: everything an agent has built there together; another agent can be created from one or adapt one into itself (the `publish-template` and `use-template` skills).

# Updates

Use the `update-self` skill to pull improvements from the upstream template repo, and the `submit-upstream-changes` skill to push shared changes (skills, scripts, config) back upstream.
The upstream is defined in `system/config/parent.toml`.

**Finding a defect in built-in code is itself a reason to escalate it upstream -- the user does not have to ask.** Built-in means mngr (installed from the commit `pyproject.toml` pins), vendored (`system/vendor/`), from the initial template commit, or arrived via an `update-self:` merge; the `/assist` skill's "Classify the cause" section has the exact test. The code that needs changing is upstream's, so a local ticket cannot reach it: every workspace that hits the same bug would rediscover it and bury it again. Two channels, by what you have:

- A diagnosis, no fix: report it, using the POST in `.agents/shared/references/report-built-in-issues.md`. It pops a modal for the user to review and send, so the human still gates it. One report per pass, covering everything you found -- not one per issue.
- A fix you can stand behind: `submit-upstream-changes`, which opens a PR against the parent template repo. Not for mngr: a fix there is its own PR on the mngr repo, not a template one, so an mngr defect goes in a report.

Fixing it locally is *not* an alternative: a fix to a file that is byte-identical to the release only manufactures divergence the next update has to reconcile. "Recorded in `tk`" is not a valid end state for a built-in defect -- either escalate it, or tell the user plainly that you found one and are not escalating it, and why.

# Using crystallized skills

- **A bare slash-command message invokes the skill of that name.** A user message that is exactly `/name` (possibly with arguments), such as `/assist`, means: read `.agents/skills/<name>/SKILL.md` and follow it as the user's instruction. Do it silently -- read the file without commentary and reply with what the skill says to reply, nothing else. Never narrate the mechanism ("I'm using the assist flow...", "let me look up that skill"): the user typed a command, not a question about how commands work. (Some harnesses expand these commands into the skill's instructions before you see them; if you are reading the raw `/name` text, the expansion is yours to do.)

- **Prefer an applicable skill over reinventing.** Skill descriptions are auto-injected into your context, so match by purpose, not by name.

- **Follow a skill without naming it.** Describe the work, not the skill, even when your harness tells you to announce which skills you use. Repeat a skill's name only after the user has used it (`.agents/shared/references/user-facing-language.md`, "Skills in particular").

- **Run the creation, don't redo its job.** When a creation already does what's being asked -- an app that ingests this kind of data, a skill that runs this process -- run it, or extend it and run it. Producing the same result by hand beside it leaves the creation untested against the real case and the user with two sources of truth.

- **Run a skill's steps one at a time in chat.** When a skill exposes per-step subcommands (plus a `run all`), drive the subcommands individually and surface their results, so the user gets a live progress view, pausing only at the skill's declared `[prose]` steps. Reserve `run all` for headless or scheduled runs where there's no chat to show progress in. The progress view mirrors the skill's rough shape, not its exact step list: collapse subcommands the user would see as one thing into one plain-English title, and never use a subcommand's name as a title (see "Task management").

- **Live first, ratify at turn-end.** Handle the user's immediate request *live* in the current chat to keep it interactive; at turn-end, formalize the work through the relevant lifecycle skill, which runs its hardening pass in a background worker (never inline in the main agent). Route by situation:
  - Net-new task needing research or experimentation -> `do-something-new` (it routes to `fetch-process-show` for data or `build-app` for a web view).
  - Just-finished work that's cohesive, likely to recur, and mostly deterministic -> `crystallize-creation` to promote it into a committed, tested skill.
  - A skill errored or gave a wrong result -> work around it live, then `heal-creation` at turn-end. Never patch the skill inline.
  - You changed an existing skill, or a skill ran but needed manual post-processing -> `update-creation` at turn-end so the change is verified and the skill swallows the gap.

  For non-skill contract-bearing files (hook scripts, this file) there is no worker pipeline -- apply the live change carefully and add manual rigor at turn-end (real fixtures, end-to-end exercise of new code paths).

- **A change to hardened code carries its tests.** When you change code a harden pass already covered, extend that code's tests in the same commit. Code a change leaves untested is a regression even when it works.

# Apps and services

**Before editing any code that belongs to a supervisord program -- an app (a window the user can open) or a background service -- load the `update-app` skill first.** It owns the live change loop (apply, verify, refresh) and the turn-end hardening flow; do not hand-edit an app's or service's code or its `system/supervisord.conf.d/<name>.conf` without it. It reads the app's `app.toml` first: a critical app (the shell, the chat, the terminal, or any app that declares `critical = true`) and the shared `system/libs/workspace_ui/`, `system/libs/workspace_layout/`, and `system/libs/workspace_themes/` libraries take its careful flow, which never edits the served tree.

Apps and background services both run as supervisord programs, each declared in its own `system/supervisord.conf.d/<name>.conf` (pulled in by an `[include]` glob in `system/supervisord.conf`, which holds only the daemon's own config).
Supervisord (launched by `bootstrap` after first-boot setup) supervises them; each program writes its own rotated logs under `/var/log/supervisor/<name>-stdout.log` and `/var/log/supervisor/<name>-stderr.log`.
To add, change, or remove a service, add/edit/delete its own `system/supervisord.conf.d/<name>.conf` and run `supervisorctl reread && supervisorctl update`. An app you built or installed (one with a record under `system/config/apps/`) is the exception: its program file, and the `.agents/skills/` link to each skill it carries, are generated from its `app.toml` and its record, and a program file begins with a comment saying so. Never edit one: change how the app runs in its `app.toml` (`[run]`, `[[services]]`, `[[secrets]]`), run `uv run --no-sync app-install regenerate <name>`, then `supervisorctl reread && supervisorctl update`. `uv run --no-sync app-install check` says whether the generated files match, and `uv run --no-sync app-install uninstall <name>` removes such an app while keeping its data. The record (`system/config/apps/<name>.toml`) is never edited by hand either: what else in the workspace uses the app is listed there with `uv run --no-sync app-install reference add <name> <path> --note "<the surface it uses>"` (and taken out with `reference remove`). Nothing outside an app holds that app's port: find another app's URL by name, with `resolve_app_url` from `imbue.app_sdk.apps` (from a script or a skill: `uv run --no-sync python -c 'from imbue.app_sdk.apps import resolve_app_url; print(resolve_app_url("<name>"))'`). To bounce an app after a code change use `uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart ...`, never `supervisorctl restart <name>`: a scaffolded app's program block carries `startsecs=30`, so `supervisorctl restart` blocks for 30 s although the app answers within a second; the script asks supervisord to start without waiting and reads readiness from the port. Inspect with `supervisorctl status` / `supervisorctl tail -f <name> stderr`.
See the `update-app` skill for details.

**Sharing, taking and updating an app.** An app you built or installed is one directory, and it travels on its own. `publish-app` publishes it, only when the user asks; `install-app` adds an app someone published or shared, from its repository's URL, and sets it up with the user; `update-installed-app` brings a newer version of an installed app in over this workspace's own changes to it. A template shares a whole workspace instead. `uv run --no-sync app-install list` shows what each app is to this workspace (`state`: `owned` for one built here, `installed` for one added from someone else's repository, `modified` for an installed one this workspace has changed) and whether it `is_linked`.

An app can have two repositories, and they are different things. The **published repository**, named after the app, is private unless the user asked for a public one: one scanned and filtered commit per published version, created and written only by a publish, and what other people install from. The **dev repository**, `<name>-dev`, is always private: it holds the app's directory with the app's own history, and while workspace sync is on the GitHub sync service keeps it current by itself. An app gets one when `uv run --no-sync app-install link <name>` is run for it, from the repo root of the live workspace and never in a worker's worktree, since it moves the workspace's own branch: the `github-sync` skill runs it for every app when sync is enabled, `build-app` after a new app's first commit when sync is already on, and `update-self` after an update. A dev repository has had no secret scan and carries the message of every workspace commit that touched the app, so never make one public, and tell the user what it holds before they give anyone access to it (the `github-sync` skill).

**A request about GitHub can mean three things.** Do the one the user asked for. When it is unclear which, ask once, and say the difference in a line each, in the user's terms:

- **This app's own repository** ("push this app to GitHub", "put this on GitHub"): a private repository holding just the app and its history. It shows the changes to that one app, and suits an app they may later publish or run on its own. Give the app its repository without syncing the workspace (the `github-sync` skill, "One app, or the whole workspace").
- **The whole workspace** ("back up my Studio", "sync everything to GitHub"): one private repository of everything committed here, updated on every change. It is closer to a backup (the `github-sync` skill).
- **Publishing** ("publish", "share", "release", "so others can install it"): a version of the app other people can install, private unless they ask for public (the `publish-app` skill).

Choosing one never turns on another: a request about one app does not enable workspace sync, and neither of the first two publishes anything.

Anything that runs on a schedule and then exits (a sync, a health check, a skill run every morning, the weekly Caretaker -- off by default) is a **routine**, made with the **`manage-routines`** skill, never a supervisord program or a cron line; the Routines app is where the user sees them. After building or editing any service, use the `check-app-errors` skill to scan `/var/log/supervisor/` for errors (a clean exit code does not mean the service is healthy).

# Git

Commit all your changes locally. Do not wait for user confirmation for anything before committing; there's no cost to having more commits in the history. Users may not care about git state in general and will oftentimes never instruct you to commit, so you should just commit every logical unit of work. It's okay if you make a commit whose changes you must later revert after feedback.

**Git is invisible plumbing, like `tk`.** The user cares about exactly one property of it: their work is kept, and any change can be undone. They never need to hear how. So commit silently, and keep git vocabulary out of everything the user reads (chat, progress-view titles and summaries): no "committed", "branch", "pushed", "merged", "PR", "rebase", "checkout", "diff", "repo", "revert". If the record itself is the news ("did you save that?"), say "it's saved and I can undo it". If you must undo something, say "I'll put it back the way it was", not "I'll revert the commit". Full vocabulary and rewrites: `.agents/shared/references/user-facing-language.md`. Use git words only when the user used them first or asked how the saving works.

## Describing each change for the user

The Changes app shows the people using this workspace, in plain English, what changed in each app, skill and Studio, and who asked for it. It reads a short note on each commit, which you write right after committing, with one command run from the repo root:

```
uv run --no-sync user-changes note --show app:articles "You can now hide articles you've read, because you wanted a shorter list"
uv run --no-sync user-changes note --show app:articles "..." --hide skill:article-aggregator   # several apps: one entry each
uv run --no-sync user-changes note --nothing    # looked at: nothing a user would notice anywhere
```

- **Which commits.** Every commit that changes an app (`system/apps/`), a skill (`.agents/skills/`) or Studio itself (a built-in app, the workspace's look). Not merge commits, and not commits that only touch tests, shared code, routines or the workspace's own instructions. `uv run --no-sync user-changes missing` lists your recent commits that still need one; a reminder at the end of your turn names any you missed.
- **Which app.** One entry per app the commit changes, named by id: `app:<app.toml name>`, `skill:<skill name>`, or `studio` for a workspace-wide change (`uv run --no-sync user-changes apps` lists them). Put it where the user notices the change, which is not always where the files changed: a change to the skill that fills Articles goes under `app:articles`.
- **Show or hide.** `--show` if a non-technical user would ever care to read about it: anything they can see or do differently, and behind-the-scenes speed or cost improvements they could notice. Close calls are shown. `--hide` for the rest (a refactor, a test, a dependency bump); a hidden change gets no sentence.
- **The sentence.** One sentence per app, in the form "<what changed>, because <why>" (e.g. "The Bubbles view is now Cards, because the circles were hard to read"). Say what the user will notice, not how it was done. The why is the requester's own motivation in their terms; if nobody said why, leave the because-clause out rather than invent one. Use the app's display name, and avoid wording that alarms without context, such as raw costs.
- **Who asked** is looked up for you: the person who sent the chat's most recent message before the commit. If someone else asked earlier, add `--asked-by <their name>`.
- **Background workers write no notes**: a worker does not know who asked or why. The chat that launched the worker writes them when it merges the worker's work in, one note per worker commit that needs one (`--commit <id>`); the merge commit itself gets none. Re-running `note` on a commit replaces the agent's earlier note, so a provisional merge and the final one are both fine. A note a person edited in the Changes app is theirs: the command refuses to replace it.
- The notes live on `refs/notes/user-changes`, outside the commits; a trial run or a test sets `USER_CHANGES_NOTES_REF` to another ref so it never touches the live notes.

`data/` is gitignored (it holds all workspace data: `data/memories/` for Claude memory, `data/.tickets/`, per-app data, uploads, and machine state).

Chat file uploads (files a user attaches to a message) are stored under `data/uploads/`. A long paste the chat turned into an attachment (`pasted-text-<n>.txt`) is the chat's own content and is stored in that chat's folder (`data/.apps/chat/chats/<chat-id>/uploads/`) instead, so deleting the chat deletes it. Uploads can be arbitrarily large and any format, so they don't belong in version-controllable content; like the rest of `data/` they are gitignored and never pushed to GitHub, but the host-level `host-backup` service (a restic snapshot of the whole home tree) captures them, so uploads survive container loss. See `system/services/host_backup/README.md`.

GitHub sync is opt-in via the `github-sync` skill. When the user has enabled it: a `post-commit` hook auto-pushes the active branch of every checkout to `origin` (the workspace's dedicated private repo) in the background -- you do not need to push manually; the hook never blocks the commit, and output is captured at `/tmp/post-commit-push.log`. The sync service also keeps each linked app's private dev repository current (see "Apps and services"). Only git commits are synced; `data/` is covered by the restic host backup instead. See `system/libs/github_sync/README.md`.

When GitHub sync is not enabled, there is no auto-push and no GitHub remote to push to; commits stay local (the restic `host-backup` still protects the whole host dir).

- Don't include auto-generated lockfile churn (`uv.lock`, `package-lock.json`, etc.) in commits unless the change intentionally bumps a dependency. A `uv.lock` change that follows from a `pyproject.toml` change -- a dependency, or a new skill `python/` project -- is not churn: commit it.

# Silly error workarounds

If you get a failure in `test_no_type_errors` that seems spurious, try running `uv sync --all-packages` and then re-running the tests. If that doesn't work, the error is probably real, and should be fixed.

If you get a "ModuleNotFoundError" error for a 3rd-party dependency when running a command that is defined in this repo (like `mngr`), which refresh fixes it depends on *which* install you ran, because a standard workspace has two: `uv run --no-sync mngr ...` resolves from the root venv, and a bare `mngr` on PATH is the uv-managed tool that `system/scripts/build_workspace.sh` installs at build time. For the venv one, run `uv sync --all-packages`. For the tool one, run `python3 system/scripts/install_mngr.py` -- the same program the build runs, which reinstalls it with the plugins `system/config/mngr_plugins.toml` assigns it, into the pinned tool directory the build installs into and puts first on `PATH`. If `mngr` on your PATH turns out to come from somewhere else instead (a workspace created before that pin has a second copy under `/home/user/.local`), follow it with `python3 system/scripts/workspace_bare_scripts/tool_env.py drop-shadowing-mngr`, which is what the build runs next and what leaves the refreshed install the one a login shell reaches. Do not hand-roll the `uv tool install`: the ways that goes wrong (installing under the wrong `$HOME`, or with no plugins, leaving an mngr that cannot parse `[agent_types.*]`) are exactly what that program exists to prevent. `uv tool list` shows what is installed. Then try running the command again.

If you get a failure when trying to commit the first time, just try committing again (the pre-commit hook returns a non-zero exit code when ruff reformats files).

# Dealing with the unexpected

If something unexpected happens -- errors, confusing state, things not working as documented -- use the `check-app-errors` skill to find what is failing in the apps and services, and the `assist` skill to diagnose and fix a problem the user is hitting.

A background OOM-prevention daemon (earlyoom) kills ("sheds") memory-heavy processes under sustained memory pressure -- most-expendable first (an agent's build/test/browser subprocesses before the agent itself). If a command of yours dies with exit 137 (or SIGKILL/SIGTERM) and you did not kill it, confirm by checking the shed ledger at `/home/user/workspace/data/.state/oom_priority/events/shed.jsonl` for a record naming it (matched by pid or process name). If it was shed, do NOT blindly re-run a memory-heavy command -- it will likely be shed again; find a lower-memory approach (smaller batches, streaming, releasing data you no longer need) and only retry if you can. That advice is for your own ad-hoc commands. A shed command of a worker's test gate follows the gate's own shed handling (`.agents/shared/references/review-gates.md`, "A command that dies from a signal"), and memory pressure is never a reason to skip one. When an agent reports a shed to you, free memory with the user per `.agents/shared/references/freeing-memory.md`.

A backup that takes minutes (a slow `host-backup-now`, or a `BACKUP_SLOW` event in the backup events log) is caused by how many files the home tree holds, not how big they are. Follow "Slow backups" in `system/services/host_backup/README.md`, which uses `uv run --no-sync host-backup-heavy-dirs` to find the directories responsible.

`/tmp` is a small RAM disk: a tmpfs capped at about 1 GiB, whose contents count against the container's memory limit until deleted. A write past the cap fails with "No space left on device" (ENOSPC), and until you delete what filled it, everything else that writes to `/tmp` fails the same way. Keep it to small files. Anything that can run to gigabytes -- a copy of an app's data, a clone, a download, a backup export or restore -- goes on disk: a throwaway file under `/var/tmp` (outside the backup), and a copy of an app's data through `serve_isolated_instance.py --copy` (see the `update-app` skill), which checks that it fits.

# Sandboxed runtime

Some providers run the workspace container under gVisor (`runsc`), a user-space kernel that sits between the container and the host kernel. Check with `dmesg 2>/dev/null | grep -q 'Starting gVisor'` (`uname -r` also reports `4.19.0-gvisor`). Most software is unaffected, but some things do not work inside the sandbox: ptrace-based tooling (`strace`, `gdb` attach, `perf`), eBPF, FUSE mounts, `io_uring`, nested container runtimes (running docker/podman inside the workspace), and unusual `ioctl`s. Filesystem-metadata-heavy operations (`find`, `tar`, `git status` over large trees) are several times slower than on a plain kernel, and interpreter startup is somewhat slower. Do not try to install or "fix" any of these -- work around them (e.g. `--no-sandbox` for Chromium, logging instead of `strace`) and tell the user when a tool is unavailable for this reason.
