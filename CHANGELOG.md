# Changelog - workspace template

A concise, human-friendly summary of changes to the workspace template, the repository every Imbue Studio workspace is created from and updated to. Entries are categorized using the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) categories: Added, Changed, Deprecated, Removed, Fixed, Security.

For the full, unedited changelog entries, see [UNABRIDGED_CHANGELOG.md](UNABRIDGED_CHANGELOG.md).

## [Unreleased]

## [minds-v0.12.2] - 2026-12-23

The workspace side of Imbue Studio 0.12.2. Claude Code moves to 2.1.355, and the model bar offers Opus 5.6 and Sonnet 5.6. Every right-click menu in a workspace is drawn the same way and leads with the item's own actions, and the icons come from one new set. Desktop shortcuts now belong to a person, so every desktop they own shows the same list. The Caretaker's morning summary is shorter and opens with what needs you, and Showcase presents three more apps.

### Added

- Added: Showcase presents three more apps after Orchard: Margin (invoices from tracked hours), Reel Maker (turns an app into a short vertical reel) and Dither (dot-drawing canvas for iPad and Apple Pencil).
- Added: `app-manifest critical-reach` prints which critical apps a set of paths or a diff reaches (own directory, supervisord program files, runtime Python and npm dependencies, root `pyproject.toml`/`uv.lock`), read from the tree's manifests and packages rather than hand-kept lists.
- Added: The sign-in sandbox (`auth_sandbox`) can sign a workspace in through the owner's own browser for plain OAuth-redirect services: `POST /sign-in` takes `browser` (`SANDBOX` or `OWN`) and a new `POST /sign-in/callback` forwards the callback, when the sandbox is created with `AUTH_SANDBOX_CALLBACK_PAYLOAD`. mngr is pinned to a commit with `Latchkey.auth_browser_in_own_browser`.
- Added: `disk_headroom.warning_level`, the resource gauge's disk warning level (5 GB by default), which the gauge and the Caretaker's nightly check now share.
- Added: `caretaker finding <key> dismissed` keeps a problem the user explained or said to leave quiet until it gets worse; the Caretaker saves what the user said to workspace memory and reads memory before raising a problem, on non-Claude harnesses too.
- Added: Element menu `extraRows` can be check rows and one-level submenus, and action rows take an `icon` and a `tone` (`danger`, `quiet`); `/_static/context_menu.js` draws them in the workspace theme. New `.agents/shared/references/right-click-menus.md`, referenced by `build-app`, shows how an app adds its own rows.
- Added: "Copy image" in an image's right-click menu, where the page can read the image.
- Added: `system/test_context_menu_rules.py` fails on any app's right-click handler that prevents the default, user apps included, unless an `// own-context-menu: <reason> -- <why>` marker explains it.
- Added: Bug reports include recent `.log` files under `data/.tasks/` (workspace and each agent worktree) as `task-logs/<owner>/<path>`, each secret-scanned on its own, so backgrounded command and update test-gate output reaches the report.
- Added: `verify_app.py --graphics` reports how much of the browser's drawing memory a page takes as it loads and, when it is close to or over the limit, which layers take the most; `workspace_scripts.graphics_report.measuring_graphics` measures a page a script has driven to a later state. New reference `.agents/shared/references/apps/code/graphics.md` says how to keep a page within it.
- Added: The agent's avatar introduces the onboarding checklist when the agent's first work brings it up: the window slides in, the avatar stands at its corner, says two lines and goes home. A press on a window's frame, a shortcut or a pinned entry ends the visit, and reduced motion skips it.
- Added: `app_manifest.testing.serving_built_shell_modules()` serves the shell's built browser modules for browser tests of an app's real right-click menu. `system/test_user_apps_get_shell_modules_from_the_shell.py` fails on a user-built app whose Python reads those modules from the shell's build by path.
- Added: Shared reference `log-messages.md`: how apps, services and routines should word their output so the error scan reads it right.

### Changed

- Changed: `complete()` on a Claude sign-in loads no MCP server, so a claude.ai plan's connectors (mail, drive, calendar) stay out of headless runs; the chat app's one-shot calls (chat names, suggestion sets) run the same way, and `use-ai-integration` says so.
- Changed: Antigravity chat events carry agy's own timestamps, to the microsecond: a reply or error when agy finished it, a tool call when issued, a tool result when finished.
- Changed: The first-run provider page's background is Imbue Studio's new first-run warm off-white (`#faf8f2`, was `#fff8e9`), matching Studio's title bar.
- Changed: Desktop shortcuts belong to a person, not a desktop: every desktop a person owns shows the same list (kept in a new `shortcuts.json`), and a person with no list of their own sees and follows the workspace owner's until their first change. On update, each person keeps their first desktop's list; their other desktops' lists are dropped. Viewing someone else's desktop shows that person's shortcuts read-only, and "Add to desktop" is refused there.
- Changed: `workspace_layout`: `Desktop` and `DesktopView` no longer carry `shortcuts`; `InventoryDocument.shortcuts` maps each person key to their list; the shortcut ops take a `PersonTarget` (a `desktop` argument is refused) and answer `ShortcutsOpAnswer`. `workspace-layout shortcuts` and `shortcut set|move|remove` act on the target client's user with no `--desktop`, and `workspace-layout desktops` lists no shortcuts.
- Changed: `update-app`'s careful flow, `heal-creation` and update-self's critical-app leases route and lease by `app-manifest critical-reach` instead of a hand-written list of five libraries, so edits to the many other libraries the chat and shell import at runtime get a lease and rollback. Paths it names are never edited in the served tree, and a non-critical app's frontend change no longer leases the shell and chat.
- Changed: Every right-click menu in the workspace goes through the shared element menu: chats in the rail, taskbar and floating entries, desktop shortcuts, the bare desktop, overview thumbnails, launcher rows, the tray's agent and the resource gauge lead with their own rows, followed by the standard and reference rows.
- Changed: In the desktop app, web Studio and at sharing URLs, right-clicking text being edited, a selection or a plain link (on macOS, any text without rows of its own) opens the native menu, and Shift+right-click gives the native menu anywhere. Pages learn of a native menu from the handshake's new `drawsContextMenus` or `installElementContextMenu`'s `hasNativeMenu` option.
- Changed: Workspaces created on Modal or Lima run services and chats with `HOME=/home/user`, as on Imbue Cloud, so Antigravity chats find the signed-in AI accounts; on update, an existing workspace's account store moves from `/root/.minds` to `/home/user/.minds`.
- Changed: The Caretaker's disk finding fires at or below the gauge's warning level instead of at 85% used, names the space left and the level, and no longer counts a shared docker disk's host files as the workspace's own.
- Changed: On a phone, sending a chat message closes the on-screen keyboard and keeps it closed, instead of reopening it.
- Changed: The show-around tour's Discord button uses the tracked link `https://tryimbue.link/studiodiscord`.
- Changed: The `datalib` skill installs Datalib v0.64.0: `problems` rows are only `error` or `warning` (columns `stage`, `outcome`, `render_version` removed), Beeper sources can fetch older messages, the app's tabs are rows of panes with the Library tree as sole sidebar, and older stores upgrade in place.
- Changed: Claude Code moves to 2.1.355 (was 2.1.331). The model bar offers Opus 5.6 and Sonnet 5.6 in place of Opus 5.5 and Sonnet 5.5; Opus 5.6 has no fast mode. A chat still on a 5.5 model keeps showing that model's name, and Opus 5.5 keeps its fast mode.
- Changed: A fix the user asks for is made live by `update-app`, then hardened by `update-creation` with a regression test; `heal-creation` stays the route for faults the agent hits while doing something else.
- Changed: The Caretaker's morning summary is shorter and opens with what needs the user, as a numbered "Needs you" list; internal details are left out.
- Changed: The page shown while a stopped app starts, or when it can't, is reworded and restyled to the workspace's default design; a failed start offers "Try again" and "See details". The share gateway's loading page is reworded to match.
- Changed: A command run with `run_in_background.py` counts as its chat's in `workspace_memory.py` and the System Monitor, and the Caretaker no longer reports it as left behind while the chat app lists its chat.
- Changed: `workspace_memory.py list --stoppable` offers chats and workers unused the longest first, names the three largest rows it cannot offer, and, like `list`, opens with what the memory guard stopped in the last hour (`recent_sheds` in JSON).
- Changed: Bug reports read every chat they include in one `mngr transcript` call and every running agent's pane in one `mngr capture` call, so a workspace with many agents fits more in the collection time. mngr is pinned to a build that accepts several targets.
- Changed: The onboarding checklist opens 2% of the desktop's width and height in from the bottom-left corner, instead of 16 px.
- Changed: The workspace's shared icons are redrawn as one house set, in place of the Lucide outlines. In `workspace_ui`, `icon()` no longer takes `strokeWidth` or `filled` (the solid bolt and star are `zap-filled` and `star-filled`), and the set gains the glyphs apps used to draw for themselves.
- Changed: `workspace_layout`'s `Frame` may hang off either side or the bottom of the backdrop: `x` runs from `-width` to `1`. `workspace-layout place` takes such a frame, as `--frame=-0.2,0.1,0.5,0.6` when `x` is negative.
- Changed: The skill catalog takes less of Claude Code's listing budget: many skill descriptions are shorter, and `caretaker`, `handoff-summary`, `first-run-onboarding`, `harden-worker` and `blueprint-generate` are listed by name alone (`skillOverrides` in `.claude/settings.json`).
- Changed: The template names doorway 0.1.6 for its workspaces' machines, which carries curl 8.24.0's security fixes.
- Changed: mngr is pinned to its `minds-v0.12.2` release, the one the 0.12.2 desktop app ships.

### Removed

- Removed: Per-desktop shortcut routes `POST /api/desktops/<id>/shortcuts`, `.../shortcuts/move` and `.../shortcuts/remove`, replaced by `GET`/`POST /api/shortcuts/me`, `/api/shortcuts/me/move` and `/api/shortcuts/me/remove` on the requester's own list; `GET /api/inventory` and a new `shortcuts_updated` socket message carry every person's list.
- Removed: The `devices` skill, now the shared reference `.agents/shared/references/devices.md`; a creation that invoked the skill should read that file instead.

### Fixed

- Fixed: On a phone, an empty chat composer stays one line tall: a long placeholder is cut with an ellipsis instead of pushing the buttons onto a second row.
- Fixed: Workspace images build from scratch again: OpenCode 1.19.5 is installed from its GitHub release, checked against a sha256, instead of through OpenCode's install script.
- Fixed: Stopping a chat or worker also ends its `run_in_background.py` commands. Before, a command's report started the stopped chat again within seconds. The agent is told which commands will never report.
- Fixed: The System Monitor no longer shows a Stop button that always failed on the main chat, the services agent and a room's reader.
- Fixed: A themed app icon that fails to load shows the app's standard icon and is retried, instead of a broken image until the page is reloaded.
- Fixed: The error scan and the Caretaker no longer flag a zero count such as `"failed": 0` or `failed=0` as a failure.
- Fixed: Stopping the Screen while its session starts no longer leaves a `dbus-daemon` running. The session's bus is at `unix:path=/tmp/screen-runtime/bus`, which programs started by `screen run` and the browser fleet now join.
- Fixed: `app-manifest select-tests` lists a build of the shell's browser modules before a user-built app's suite when the checkout lacks them, so its right-click menu tests no longer fail with 404s in a fresh worktree.
- Fixed: A window dragged or resized partly off a side or the bottom of the desktop stays where it is released instead of sliding back inside; part of its title bar always stays in reach. A workspace returned to an earlier version ignores an arrangement saved with such a window, so all of that desktop's windows start minimized, at their default places.
- Fixed: The live view of a reply Claude is writing works with Claude Code 2.1.355: the reply no longer disappears while a message is queued under it, and a tool summary such as "Ran 3 shell commands" is no longer read as part of it.

## [minds-v0.12.0] - 2026-12-16

The workspace side of Imbue Studio 0.12.0. An app that uses more graphics memory than the browser allows no longer makes the rest of the workspace flicker or go blank, the chat app no longer grows in memory with every agent listing and message, and a suggestion picked while dictating is sent. Showcase installs an entry published as an app with `/install-app`, a workspace's update still fetches the public template and mngr when its GitHub connection has expired, and one-shot completions on a ChatGPT plan run with no tools.

### Added

- Added: `update_self.py fetch-upstream` adds a missing `upstream` remote, completes a shallow clone and fetches the tags, forced; update-self's Steps 2 and 3a and the worker's Step 1 fetch with it and stop on a failed fetch, which `version-ceiling.md` lists among the faults that end a pass `STUCK`.

### Changed

- Changed: mngr is pinned to its `minds-v0.12.0` release, the one the 0.12.0 desktop app ships.
- Changed: Showcase's "Add to my workspace" starts the chat with `/install-app <repository>` for an entry published as an app (Apartment Hunt, Talk to Write, Contract Tracker); entries published as templates still start with `/use-template <repository>`.
- Changed: `install-app` and `use-template` first check which files are at the root of a GitHub repository they were given, and quietly switch to the other skill when the link is the other kind, before asking the user to trust the source; a private repository the check cannot read switches the same way once it is downloaded.
- Changed: `complete()` on a ChatGPT plan is tool-less: `codex exec` runs with its shell, file edits, images, web search and the ChatGPT account's connectors and plugins switched off, and `system` replaces codex's own instructions; the call fails if a codex release no longer knows one of the switches. The chat app's own one-shot calls on a Codex account (chat names, suggestion sets) run the same way.
- Changed: `use-ai-integration` describes `complete()` on a ChatGPT plan as tool-less and no longer sends untrusted text away from a ChatGPT or Google sign-in; for a Google sign-in it names what agy refuses and the one tool it keeps (its own web search).
- Changed: The shell sends `Origin-Agent-Cluster: ?1` on every response, and so does every response on the shell's origin over a share, the gateway's own loading page and refusals included, so a Chromium browser draws the desktop (taskbar, window frames, avatar) in a process of its own and each app's page gets a graphics memory budget of its own.
- Changed: The app_install, publish-template and system_interface test suites run git without the global or system git config, allow the dev-repository and publishing end-to-end tests 60 seconds, and wait for the fullscreen strip's controls and the size menu before clicking, so they pass in a busy workspace with GitHub sync on.

### Fixed

- Fixed: An app that uses more graphics memory than the browser allows no longer makes the rest of the workspace flicker or go blank: the damage stays inside that app's own window.
- Fixed: The chat app no longer grows by one mngr context for every agent listing, message send, key press and agent start (1.5 GiB after four days in a workspace whose own app polled `GET /api/agents` every ten seconds); every call now closes its context's provider instances when it ends.
- Fixed: A suggestion picked while the microphone is in use is now sent: it ends the dictation as a press of Send does, and goes out after the words heard so far, on a line of its own.
- Fixed: update-self and `system/scripts/fetch_mngr_assets.sh` fetch public GitHub repositories past a latchkey gateway that refuses them. With GitHub sync on, an expired or revoked GitHub connection made the gateway refuse even the public template and the public mngr pin, and the apply rolled back; a fetch, install or sync whose failure names the gateway now runs once more without the gateway's git config entries, and when that fails too the error says to reconnect GitHub in the workspace's Permissions tab.
- Fixed: `app-install link`, `install` and `update` work in a workspace whose filesystem reports other file timestamps than git recorded for a fresh checkout: they refresh the git index before running `git subtree`, which otherwise refused every such checkout with "working tree has modifications".

## [minds-v0.11.9] - 2026-12-16

The workspace side of Imbue Studio 0.11.9. A new workspace's welcome offers describing what you want to make, seeing what others have made, or learning about Studio, and the show-around tour is redesigned as nine cards in speech bubbles, run from the onboarding checklist, which now opens once the agent has worked for a while. Chat suggestions are a numbered list above the composer. App pages can ask Imbue Studio in a browser for the microphone, so dictation works there once you allow it. On a phone, the workspace's avatar toggles the chat, and Studio's title bar gets out of the way while an app fills the screen. A failed turn's card moves the chat to another provider as soon as an account is picked. Applying an update builds its frontend bundles ahead of time, so it is no longer rolled back when memory runs low, and an idle workspace uses less CPU. The Datalib app works in a workspace shared under `imbue.space`, and the `datalib` skill installs Datalib 0.63.0.

### Added

- Added: `create_worker.py switch-account --name <worker>` moves a worker to the lead's account (or `--account <id>`). Workers and leads are addressed by chat id (`lead_agent`, `worker_chat_id`, with the launching agent's own id in `lead_agent_id`), so they still find each other after an account switch, and a handed-off worker stays a worker. An agent moved to another account is told so ("Moved to another account"), along with which of its workers are still on the old account.
- Added: App pages ask Imbue Studio in a browser for a microphone their frame was refused (`minds:request-microphone`, handshake `grantsMicrophoneOnRequest`, embed contract v24). Dictation now says Studio will ask, instead of saying it cannot listen.
- Added: On a phone, the bottom bar's last control is the workspace avatar, which toggles the chat, and "Open something" is the first row of the windows list. Inside Studio, the workspace asks Studio to hide its title bar while an app fills the screen (`minds:titlebar-wanted`, embed contract v25).
- Added: Caslon Ionic display face (`/_static/fonts/caslon-ionic-400.woff2`), used for the first-run provider page's title.

### Changed

- Changed: A new workspace's welcome offers "Describe what you want to make" (recommended), "See what others have made" (opens Showcase) and "Learn about Studio" (ids `start-showcase`, `start-learn`). The scripted ideas flow is gone, and no pick starts the tour.
- Changed: The onboarding checklist opens by itself after 15 seconds of unbroken agent work, instead of on the first message. The shell's `tour_start_ms` parameter is renamed `checklist_wait_ms`.
- Changed: Redesigned show-around tour: nine cards in animated speech bubbles, with service logos, a phone QR code and Discord/Slack buttons. It only goes forward (no Back), no longer pauses while the agent answers, and Exit opens nothing.
- Changed: "Build an app" (Things to try and the checklist) sends the chat "Can you help me build an app?", and the agent replies with the describe-your-problem prompt. This replaces the coach mark and the checklist card.
- Changed: Chat suggestions are a numbered list floating above the composer, with Hide/Disable, and the answered one is checked off.
- Changed: On a failed turn's card, "Switch to another provider" and "Sign in again" move the chat as soon as an account is picked. A handoff still asks first.
- Changed: A new `build-app` app stays `internal` (off the launcher, the desktop and share surfaces) from scaffold until `app_build.py go-real`.
- Changed: `update-app` sends repairs to `heal-creation`: a workaround in chat now, plus the fix from a worker started in the same turn. `AGENTS.md` applies this to apps and services as well as skills.
- Changed: The `datalib` skill installs Datalib v0.63.0 (was v0.62.0). The search key `node:` is now `under:`, and Google Drive's `captures.native_revision_id` is gone.
- Changed: Lower idle CPU: the in-container `mngr observe` no longer re-reads every agent every 3 seconds between its 60-second discovery polls.
- Changed: Type-check ratchets, including the one `build-app` scaffolds, run `ty` 1.0.0 (was 0.0.87).
- Changed: mngr is pinned to its `minds-v0.11.9` release, the one the 0.11.9 desktop app ships.

### Fixed

- Fixed: The update apply builds every frontend bundle in the worker instead of falling back to a live `npm ci`, which could be killed on low memory and roll the update back. It now takes `--worker-tree <work_dir>` (replacing `--worker-bundle`) and reads frontends from the npm workspace (`app_manifest`'s `npm_workspace.py`). A `workspace_voice` change now rebuilds the chat bundle.
- Fixed: The Datalib app no longer answers every request with `421` in a workspace shared under `imbue.space` (`DATALIB_ALLOWED_HOSTS`).
- Fixed: Opening a chat from Imbue Studio no longer fails with "Couldn't show that chat" when the workspace is busy. Layout ops now wait up to 8 seconds (`ShellLayoutClient(op_timeout_seconds=...)`).
- Fixed: A window the shell opens by itself, such as the checklist, no longer takes the keyboard from the composer or a field.
- Fixed: A note in a workspace's `docs/VERSION_HISTORY.md` no longer fails update-self's built-in tests.
- Fixed: The "may not have arrived" notice clears for a visitor's message and for one merged with background-task reports.
- Fixed: `user-package-migration relock` writes the lines it adds to `pyproject.toml` inside their own table, not below the comment heading the next table.

## [minds-v0.11.8] - 2026-12-15

The workspace side of Imbue Studio 0.11.8. Failures in Chat, Files, the Screen, Routines and the desktop shell read as plain sentences with next steps, and can offer "Ask an agent to fix this". Gemini can be signed in to with an API key. Routines pause while an update applies, so a run is no longer cut off by the restart. The System Monitor can stop workers, test runs and browsers and quit built-in apps. An idle workspace uses less CPU. Dictation on iPhone no longer runs out of memory, and no longer asks to load the speech model again in each chat. A window just restored, moved or resized no longer snaps back to its previous layout. The workspace's machine moves to doorway 0.1.5, whose gateway reads request bodies of up to 64 MiB, and workspaces install latchkey 3.33.2.

### Added

- Added: Gemini sign-in with a Gemini API key ("Use an API key"), checked with Google when pasted, optionally behind a proxy (`GEMINI_API_KEY=` / `GOOGLE_GEMINI_BASE_URL=` lines). Chats run on `agy` billed per token. `ai_integration` lists it as `api_key`: `complete()` calls the Gemini API through litellm (default `gemini-3.8-flash`), and `run_task()` runs `agy` on the key.
- Added: "Ask an agent to fix this" on failures across the workspace. It sends an `/assist` task naming the app and window to the chat about that app, or to the main chat (`shell:ask-agent`, `askAgentToFix`). Built-in apps' failures can also offer "Report a bug" (`shell:report-bug`, embedder `opensHelp`).
- Added: Shared failure UI in `workspace_ui`: one reader and wording for every failed request (`user_facing_message`, `detail`, `routine`, `kind`), a collapsed "See details", lasting toasts with buttons on a new `z-toast` layer, the in-page `FailureState` (and the app contract's `mountFailureState`), and `primary-inverse`/`secondary-inverse` button variants.
- Added: `routines report-failure "<why>"` records a run as failed even though its command exited 0 or its agent answered. A run a chat's agent started records and shows that chat ("Started from a chat").
- Added: The shell's client-activity log records onboarding events: tour, checklist and Getting Started clicks; provider page and provider sign-ins and removals; first-chat suggestions; `checklist_item_done`, `user_app_built` and `owner_arrived`. It also records `is_owner` on message and window events. They arrive through the new `shell:onboarding-activity` message and the `/api/onboarding-activity`, `/api/provider-activity` and `/api/first-chat-activity` routes, and carry no typed text, paths or account names.
- Added: `workspace_memory.py stop` (with `--force` for something in use) and `cleanup`. The System Monitor gains Stop for workers, test runs and browsers, Quit for built-in apps and the Screen, and asks again before stopping something in use. The Caretaker's nightly check finishes deferred stops and asks about leftover or zombie processes (`oom_priority.leftovers`).
- Added: `check-app-errors` and the Caretaker's nightly check flag a command routine that keeps succeeding while its log reports failures (`SUCCEEDS_WITH_FAILURES`), and they catch lower-case `error:`/`fatal:`/`level=error` lines.
- Added: Launch paths may declare a `text_param`; Chat's `app-chat` path takes a `message` that is sent to the chat about the app.
- Added: `app-manifest[testing]` shell stand-in helpers for testing app pages framed by the shell (`shell_stand_in_page`, `shell_messages`, `answer_ask_agent`).

### Changed

- Changed: Failures in Chat, Files, the Screen, Routines and the desktop shell read as plain sentences with next steps, replacing native alerts, "HTTP 500"-style text and internal reasons. Chat failures appear in a per-chat composer notice, a toast naming the chat, or an in-page failure state. Chat's failed-turn card names more kinds, such as a conversation too long or a model not found. The Files server answers refusals with sentences and kinds, and the Screen's browser routes with sentences.
- Changed: Routines pause while an update applies (`routines pause-for-update` / `resume-after-update`). `update-self` uses them, so a run is no longer cut off by the restart, and a paused run goes first afterwards. Run now is refused during the pause.
- Changed: The chat's delete and restart confirmations and the phone's "Close all" use the workspace's own dialog instead of browser pop-ups. Tool chips, Files tiles, theme tiles and other controls use the shared hover tooltip (new `tone: "danger"`) instead of the browser's `title`.
- Changed: Antigravity (agy 1.5.x) and Codex tool chips show past-tense captions and proper icons instead of "Running tool…" and generic wrenches.
- Changed: On an OpenAI API-key account, `complete()`, `run_task()` and the chat's one-shot calls go to the `openai_base_url` in the account's codex `config.toml`, so proxy-only keys work from code. An unreadable or invalid config makes the account unusable.
- Changed: Built-in issue reports to Imbue leave out defects an update has since fixed and known-flaky tests that pass on rerun.
- Changed: `preview_app.py up`/`check` and `test_user_packages_are_standalone.py` refuse a user package whose `[tool.uv.sources]` path points into a worktree or outside the checkout (as `uv add --editable <abs path>` leaves).
- Changed: Idle CPU drops: `.claude/settings.json` no longer re-runs the status line every 2 seconds, and the Screen reads its window title over an X connection instead of spawning `xdotool`/`wmctrl` every second.
- Changed: Workspaces and the sign-in sandbox image install latchkey 3.33.2 (was 3.33.1).
- Changed: `assist` treats a description starting "Imbue Studio showed the user this failure" as the user's reported failure and does a named task without asking first. `update-self` rollback notices hide the restart command behind "See details".
- Changed: mngr is pinned to its `minds-v0.11.8` release, the one the 0.11.8 desktop app ships.
- Changed: The template names doorway 0.1.5 (`system/config/doorway.toml`), so a workspace updated to this release asks its machine for it. On 0.1.5 a machine's gateway reads request bodies of up to 64 MiB (was 32 MiB).

### Fixed

- Fixed: A workspace leased from the imbue-cloud pool no longer opens the "Nightly check-up" chat with the Caretaker's introduction minutes after creation (`caretaker handed-over` restarts its clock at handover).
- Fixed: Dictation on iPhone no longer runs out of memory after a reload or two. The voice detector shares the speech model's ONNX runtime, capped at 1 GB.
- Fixed: Dictation no longer asks to load the speech model again in each chat, and Safari asks for the microphone once per visit instead of once per chat.
- Fixed: A window just restored, raised, moved or resized no longer snaps back to its previous layout.
- Fixed: The onboarding checklist no longer opens on a "Starting Onboarding checklist..." page when the shell shows it by itself (`is_app_started_first`).
- Fixed: Stopping a worker from the System Monitor no longer makes its lead treat it as a crash and restart it. Quitting an app closes its windows instead of leaving them to start it again.
- Fixed: An `agy` call ended by a model or API failure raises `ProviderCallError` instead of `ProviderTimeoutError`.
- Fixed: An app the user built as a wrapped server (`app-install add`) counts as built, so the checklist ticks "Build an app".
- Fixed: On a phone, the update notice stacks its message above its buttons instead of squeezing it into a narrow column.

## [minds-v0.11.7] - 2026-12-14

The workspace side of Imbue Studio 0.11.7. The browser on a workspace's Screen fills it, instead of running wider than the Screen with only its left part visible. Stopping a recurring chat or flushing its queue no longer lets a recurrence start while the chat's agent restarts, and accepting cloud connections on a permission card left by an earlier recurrence no longer disturbs the current one. A share whose relay token is rejected stops logging in to every relay and retries on a slower schedule. An app whose description is too long fails to register with a clear error. The `datalib` skill installs Datalib 0.62.0, and the workspace's machine moves to doorway 0.1.4, which loads latchkey 3.33.2.

### Changed

- Changed: The `datalib` skill installs Datalib v0.62.0 (was v0.61.0): a Google Chat source, `datalib-pipeline sync --no-follow`, one spelling per search key (`source:`, `node:`; `source_id:` is refused), and a step whose config entry omits `network` is no longer denied internet.
- Changed: The template names doorway 0.1.4 (`system/config/doorway.toml`), so a workspace's update moves its machine from 0.1.3 to 0.1.4 before it changes anything in the workspace. Doorway 0.1.4 loads latchkey 3.33.2, which streams a request's body instead of holding it in memory.
- Changed: mngr is pinned to its `minds-v0.11.7` release, the one the 0.11.7 desktop app ships.

### Fixed

- Fixed: The browser on the Screen fills it: the Screen service maximizes Chromium's main windows after each launch and each Screen size change, instead of leaving them wider than the Screen with only the left part visible. Fixed-size Screens are unchanged.
- Fixed: When the connector rejects a share's relay token (HTTP 401), the share gateway stops using the cached assignment and takes the stack down, then retries on the 15s-to-15m schedule (`status.json` shows `retrying`). Before, frpc kept logging in to every relay every 10 seconds.
- Fixed: A queue flush or Stop in a recurring chat no longer lets a recurrence start while it restarts the chat's agent: like an interrupt, it refuses recurrence calls (`converging`, "The chat's agent is being restarted. Ask again once it is up.") until the restart ends.
- Fixed: Accepting cloud connections on a permission card left by an earlier recurrence turns them on without restarting or messaging the current recurrence's agent.
- Fixed: An app whose description exceeds the registry's 200-character limit fails to register with an error naming the limit, instead of registering and then losing its launcher tile and windows.

## [minds-v0.11.6] - 2026-12-13

The workspace side of Imbue Studio 0.11.6. A new workspace's first page arrives sooner: its first boot starts the share gateway, the shell and the chat ahead of everything else. A new workspace's first chat plays its welcome on the agent's animated character. Agents you invite can be given or lose apps without a new invite, waiting invites can be listed and cancelled, an invite lasts twenty-four hours, and every agent's join is signed by its own key. A failed chat turn shows as a card with a plain-words reason and a way forward, and a Claude usage-limit failure can be retried when the limit resets. Chats on Codex, Pi, OpenCode, Antigravity and Grok read the workspace's shared memory, and the workspace's machine moves to doorway 0.1.3, which loads latchkey 3.33.1.

### Added

- Added: Codex, Pi, OpenCode, Antigravity and Grok chats read the workspace's shared memory (`data/memories/`, which Claude writes) before their first reply and before saying they don't know something about the user.
- Added: A new workspace's first chat plays its welcome on the agent's animated character, which then flies into the desktop's floating avatar. The app contract gains `avatarHold`, `avatarFlight` and `onAvatarFlightTaken` (`shell:avatar-*` messages) and `boxInFramingViewport`.
- Added: The wallpaper chooser's "Add" and "Generate" tiles draft a request into the chat; Add attaches the picked picture via the new `shell:attach-files` / `onAttachFiles` contract.
- Added: The onboarding checklist has a desktop shortcut and launcher rank 12, right after the chat; existing desktops gain the shortcut on update.
- Added: Datalib can be framed by shares on `imbue.space`, production's new sharing domain.
- Added: `preview_app.py check` boots a private instance from a checkout, calls each `--call '<METHOD> <path> [<json body>]'` (later calls can use `{2.id}` from earlier answers), and takes it down; `verify_app.py --loads-cleanly` fails on a script error or failed request while the app's page loads.
- Added: `app-manifest ensure-frontends` runs `npm ci` and `npm run build` only when a frontend's install or bundle is out of date (hard-linking a worktree's install from its checkout when possible); `select-tests` and the update, harden and critical-app guides use it in place of `npm ci && npm run build`.
- Added: A Claude usage-limit failure offers "Retry when the limit resets": the chat app resends the refused message a minute after the reset unless the user has moved on.
- Added: Visiting agents: a second invite from the same machine merges into its access instead of replacing it, an owner can add or remove an agent's apps (`PATCH /_agent/grants/<id>`, `agent-access edit`), and waiting invites can be listed and cancelled (`GET`/`DELETE /_agent/invites`, `agent-access invites`/`cancel-invite`).
- Added: Manifest/registry title bar value `"preview"` (`TitleBarStyle.PREVIEW`, `forward_port.register(title_bar=...)`).

### Changed

- Changed: The title, label and body type roles are 14.5px (title and label 14.5/17, body 14.5/20), down from 15px, in every app through the shared `workspace_ui` tokens.
- Changed: `AGENTS.md` and `running-python.md` tell agents that code needing other workspace code imports it instead of starting it as a process, and that `uv run --no-sync` is only for commands an agent runs.
- Changed: Spend wording follows `use-ai-integration`'s "Cost and usage limits" everywhere (build worker estimates, `fetch-process-show`'s cost gate, `stopping-for-the-user.md`): dollars on an API key, and on a plan, calls and tokens that use the same limits as the user's own chats.
- Changed: Latchkey moves to 3.33.1 (was 3.32.0) and the Antigravity CLI (`agy`) to 1.5.29 (was 1.5.8), adding Gemini 4 Neon (Medium).
- Changed: A new workspace's first page arrives sooner: the creation boot holds back programs other than the share gateway, shell and chat until the shell and chat accept connections (plus ten seconds), the share gateway starts without waiting for its relay credential, and the provider page shows with the shell's first drawing (new manifest key `first_run_provider_step_path`).
- Changed: The names under desktop icons pick their ink and shadow from the wallpaper, and a selected icon wears a see-through band instead of a shadow.
- Changed: The wallpaper, avatar and theme choosers share one layout; a wallpaper applies on press, with no Save.
- Changed: The chat's icon is a filled speech bubble, and the first run's "Add another AI" dialog shows its lanes as compact tiles so all fit on a laptop screen.
- Changed: `build-app` gets a new app real sooner: the chat draws the real page against an exact contract while `assets/sketch.js` fakes its routes, the worker launches once the app is named, and `app_build.py go-real` merges, restarts and checks the app, restoring the sketch on failure. `take-over` replaces `side --with-worker`; `side --checked` is gone.
- Changed: A sketch's copy of the user's fetched sample is kept under `data/.apps/<name>/sketch-data/` instead of committed, and deleted when the sketch comes down.
- Changed: Preview frames are titled "Sketch: <app>" or "Preview: <app>" and get a pale-yellow title bar, with a dashed outline in place of the app icon wherever the icon is drawn, plus a yellow border round the frame.
- Changed: A failed chat turn shows as a card with a plain-words reason, the provider's mark, buttons for the way forward (always including "Switch to another provider"), and the provider's message folded away. An exhausted plan (Claude, ChatGPT, Grok, Gemini) reads as a usage-limit error, with Claude's reset time.
- Changed: The share gateway mints its relay (TURN) credential only when the Screen service asks for relay servers (`GET /connect-info?relay=1`), instead of every half hour per running share.
- Changed: Claude Code's own memory-pressure reaper of background shell commands is turned off (`CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1` in `.claude/settings.json`), leaving shedding to earlyoom.
- Changed: Every Chromium in the workspace, not only the Screen's, is in the OOM browser band above the chats (`oom_priority.bands.raise_chromium_into_browser_band`; `CHROMIUM_EXECUTABLE_NAMES` moves to `oom_priority.bands`).
- Changed: Agent invites last twenty-four hours instead of fifteen minutes. The primer for a visiting agent with app access drops the workspace-wide Skills and Recent changes sections.
- Changed: The template names doorway 0.1.3 (`system/config/doorway.toml`), so a workspace's update moves its machine from 0.1.2 to 0.1.3 before it changes anything in the workspace. Doorway 0.1.3 loads latchkey 3.33.1 and takes request bodies of up to 32 MiB.
- Changed: mngr is pinned to its `minds-v0.11.6` release, the one the 0.11.6 desktop app ships.

### Fixed

- Fixed: Published templates include an empty version history, so their built-in skills pass validation; updating from an older template keeps the adopting workspace's own history.
- Fixed: Claude's `autoMemoryDirectory` is the absolute `/home/user/workspace/data/memories`, so its notes land in the shared folder on Lima and Modal workspaces whose chats run with `HOME=/root`.
- Fixed: The Files list view's Size column no longer spaces out sizes such as "2.7 KB" or shows a folder's dash as "- -".
- Fixed: A `run_in_background.py` command reports to its chat even when an update replaces its venv mid-run, instead of leaving the chat waiting up to four hours.
- Fixed: The "Nightly check-up" is turned back on where the user had turned off the old weekly check-up (one-time boot migration `caretaker reset-old-switch`).
- Fixed: `resolve_template_base.py` also skips an update reverted on a merged-in branch, and `migrate-workspace`'s `baseline-diff` and `classify-branches` fail with `source_command_failed` when `git` fails in the source instead of reporting nothing.
- Fixed: The hint for a push refused as too large (HTTP 413) no longer always blames an old Imbue Studio app; cloud machines have their own limit.
- Fixed: Suggestions rising in at the end of a chat no longer make the transcript bob.
- Fixed: The launch-rule test no longer flags lists such as `MODES = ("browser", ...)` that merely contain a workspace command's name.
- Fixed: An update starts again any `autostart=false` program its restart left stopped (except an app's on-demand programs), including after a rollback or `recover`, and names any that do not come back.
- Fixed: `user-package-migration relock` no longer fails with "conflicting URLs" on a package's stale `imbue-common` pin; `relock --all` relocks libraries before the packages that use them.
- Fixed: A full or read-only disk no longer crash-loops the share gateway (asking the connector again on every restart); local failures and a stack that goes down are retried on a 15s-to-15m schedule that survives restarts.
- Fixed: codex's overloaded, model-not-found and expired-sign-in errors show as failed turns instead of ordinary agent text.
- Fixed: A fullscreen window can be left on a touch or no-hover device through a new "Exit fullscreen" control.
- Fixed: A window chosen right after another was raised no longer gets covered again by the first one.
- Fixed: Typing in a terminal on Android should send each key as pressed instead of holding words back for suggestions (unconfirmed on a real device).

### Security

- Security: Every visiting-agent join must prove it holds the private half of the key it presents (the helper signs the request), so presenting another agent's public key gains nothing; a `wsvisit` installed earlier is refused at its next join and told where to get the current one.
- Security: An agent with app-only access can no longer read the whole workspace's skills and commits (`/_agent/skills`, `/_agent/changes`).

## [minds-v0.11.5] - 2026-12-11

The workspace side of Imbue Studio 0.11.5. A new app is built for real by a background worker while you look at its sketch, and takes the sketch's place when it is ready. Chats can recur: every update runs in one Updates chat and each routine run is a new recurrence of its chat. A nightly Caretaker looks after routines, services and updates in the workspace's quiet hours, with your consent. A new workspace offers an onboarding checklist that starts with a redesigned tour, code in the workspace can call a model on any signed-in account through one library, and the workspace's machine moves to doorway 0.1.2, which signing in to GitHub through the Imbue Studio GitHub app needs.

### Added

- Added: Recurring chats: a workspace program starts the next run of a chat in place under a key (`POST /api/recurring-chats/<key>/recurrences`, `message_chat.py --recurrence-key`). Each run is a fresh agent under a "Recurrence N" divider, and `tk` steps and tickets carry its `recurrence_id`. An idle recurring chat is first in the OOM kill order.
- Added: `ai_integration` library: `complete()` and `run_task()` call a model on any signed-in account except Grok, through its own CLI or litellm, and report usage and cost. `use-ai-integration` teaches it instead of copying `claude_p.py`, and the chat's titles, suggestions and account index run on it.
- Added: Nightly Caretaker: the "Nightly check-up" routine (`caretaker check`, on by default) asks the user for one consent before it changes anything. With it, it repairs failing routines and services, looks into updates that did not go through, runs harden passes in quiet hours and tidies stale tickets, and never works beside an update. `app-manifest mark-hardened` and `harden-status` track what harden passes covered.
- Added: Manifest `[window]` keys `fits_content_height` (the window takes its page's height, reported with `reportContentHeight`) and `opens_at`, `open_width` and `open_height` (where and at what size a window first opens).
- Added: `check-app-errors` surveys a workspace in one call (`scan_app_errors.py`, over the new `app_error_scan` library).
- Added: `routines fix-brief <id>`, and `manage-routines`' `workspace_timezone.py` (`show`, `set`).
- Added: `build-app` builds a new app for real from the start: a background build worker implements a written contract (routes, record shapes) while the chat shows the sketch and takes reactions, and the real app replaces the sketch when ready. `app_build.py` drives it (`start`, `amend`, `relaunch`, `side`, `go-real`, `stop`); an app that acts on the user's real accounts or has an unanswered spend question waits for the user's word. The sketch window gains `mock_frame.py finalizing` and `ready-to-switch`.

### Changed

- Changed: The agent's first work brings up a five-item onboarding checklist, starting with "Take a quick tour", in the desktop's bottom-left corner instead of starting the tour; the tour starts by itself only when the first conversation asks for it. `/api/tour` gains `is_checklist_offered`, and `resume_card_id` replaces `resume_index`.
- Changed: The show-around tour is redesigned: ten accent-coloured cards that point at their targets, ring the chat's model picker and composer + (`data-tour-target`), and stand under Imbue Studio's title-bar controls (embed contract v21).
- Changed: The first chat's welcome is shorter, suggestion pills take the design system's look, and new-chat suggestions show once the tour ends or the first conversation leaves its scripted start.
- Changed: On touch devices, bringing a chat forward no longer puts the cursor in the message box.
- Changed: Every update runs as a recurrence of one Updates chat. The update read gains `recurrence_id`, the start failures `CHAT_BUSY`, `ALREADY_RUNNING` and `NO_ANSWER`, and the schedule's `last_skip_code`.
- Changed: Each routine run is a new recurrence of the routine's chat, started through the chat app instead of `mngr` and `/clear`. A run still going is replaced (`RESTARTED_PREVIOUS_RUN`).
- Changed: The new `supervisord_client` library is the workspace's one supervisord client. The shell, Screen, System Monitor, `app-install`, `verify_app.py` and the memory guard use it instead of `supervisorctl` or their own socket code.
- Changed: Every built-in package of the root workspace builds with `uv_build` instead of hatchling. The scaffolds use it, and `validate_skill.py` and `test_packages_build_with_uv.py` refuse other backends; the update converts existing user packages.
- Changed: `create_worker.py launch` is a single `mngr create` with `--exclude-unclean`, so a worker starts from the committed tip only. A worker's checkout no longer syncs every user package's venv; `uv sync --locked` fills one when needed.
- Changed: A preview window stays open while the agent rebuilds it (`mock_frame.py rebuilding`, `preview_app.py rebuilding`/`rebuilt`, `serve_isolated_instance.py rebuilding`/`rebuilt`).
- Changed: `migrate-workspace` is restructured and its script split into modules. It copies data into the checkout (`copy-data`, which brings only chosen `data/.state/`). It recreates chats there with their titles, labels and records, and recreates rooms and custom agents. It lands the branch with `update_self.py apply`, and no longer migrates pre-declutter workspaces.
- Changed: `caretaker`, `data-pipeline-builder`, `datalib`, `github-sync`, `manage-desktop` and `use-browser` are restructured into shorter SKILL.md files with references. `github-sync` installs its program from `system/libs/github_sync/github-sync.conf`.
- Changed: Workspaces move to the `datalib` skill's pinned release at boot and during updates (`2100-datalib-pin.sh`); the switch waits while a sync runs.
- Changed: Stricter build-flow rules: agents state assumptions before the first step, `Removes existing records:` and `Decisions made:` name only what the user would care about, and harden workers never cap a store that is the user's only copy.
- Changed: Apps run a crystallized skill by importing its package (`apps/code.md`, "Running a skill") instead of starting it as a process.
- Changed: `tk` refuses changes to another chat's step and fails on unrecognized arguments.
- Changed: A Codex chat shows as working while a turn started outside the chat app runs.
- Changed: `POST /api/chats/create` with `should_wait` reports how the create ended at once, instead of a 504 or a 201 for a chat that was never made.
- Changed: Every picture of the imbue character the shell serves (avatar still, chat picture, home-screen icon) is drawn in the workspace colour.
- Changed: `fetch-process-show` no longer starts a pipeline worker: `build-app`'s worker turns the staged fetch scripts into a resumable fetch entry point inside the app, and a metered step runs on the full set only once the user agrees to the sample's estimate.
- Changed: `after-a-sketch.md` is rewritten around whether a real build is running behind the sketch. Crystallize passes on an app get the requirements that changed after its build started, and the nightly Caretaker skips harden passes on apps still shown as sketches.
- Changed: The template names doorway 0.1.2 (`system/config/doorway.toml`), so a workspace's update moves its machine from 0.1.1 to 0.1.2 before it changes anything in the workspace. Doorway 0.1.2 loads latchkey 3.32.0, which signing in to GitHub through the Imbue Studio GitHub app needs.
- Changed: mngr is pinned to its `minds-v0.11.5` release, the one the 0.11.5 desktop app ships.

### Removed

- Removed: `oom_priority.supervisor_rpc` (use `supervisord_client`), the `use-ai-integration-skill` package (import `ai_integration.claude_p`), `mock_frame.py close` (use `rebuilding`), `migrate-workspace`'s `map-paths`, `rewrite-refs` and `data-excludes`, and `caretaker_check.sh` with its `permissions.md`.

### Fixed

- Fixed: A message sent to a Grok chat after a workspace restart reaches it instead of staying queued and being dropped.
- Fixed: Deleting a chat whose agent is already gone destroys its other agents instead of leaving them to come back as chats.
- Fixed: `message_chat.py`'s `mngr` fallback reaches the chat's active agent instead of restarting a moved chat's archived first agent.
- Fixed: `create_worker.py await` no longer reports a worker that is still launching as idle (exit 76).
- Fixed: update-self's agent upgrade allows 60 seconds plus 15 per agent, so it no longer stops partway on a workspace with many stopped agents.
- Fixed: A workspace colour picked in Imbue Studio is no longer replaced by an older one when two refreshes overlap.
- Fixed: Clicking an entry in a background window that brings another window forward leaves that window in front.
- Fixed: `resolve_template_base.py` skips an update that was reverted or rolled back, so `migrate-workspace` no longer lists that update's files as the user's edits.
- Fixed: The whole-tree checks in `test_python_launch_rules.py` no longer time out in a busy workspace and fail every harden pass's test gate.

## [minds-v0.11.4] - 2026-12-10

The workspace side of Imbue Studio 0.11.4. The built-in apps and the desktop are rebuilt on a workspace design system, with a new theme contract that existing themes are moved to at boot. A shared workspace's tunnel now trusts only its relay's pinned certificate. GitHub can be connected through the Imbue Studio GitHub app, chats show when they were last active, Antigravity lists the account's own models, System Monitor has a new frontend with exact memory figures, and a workspace updates to its channel's own workspace pin.

### Added

- Added: Workspace design system: tokens in `system/libs/workspace_ui/src/tokens.css` (layer-first `--color-*` names), ABC Diatype type, rebuilt and new shared components, the guide `docs/system/design-system.md`, and a CI design check (`check_design_system.py`).
- Added: Grok Build is a chat harness: the provider chooser signs in with `grok login` (new `url_then_wait` sign-in shape), and grok chats send, queue, stop, send-now, switch models and efforts, and get suggested replies and names; each is bound to its account by `GROK_AUTH_PATH`.
- Added: Chats show when they were last active ("Last message 3 days ago" under the chat, a short age in each list row), and the chat list orders by it; the snapshot gains `last_active_at`.
- Added: The composer's paperclip is a "+" menu with "Connect your data" and "Attach files".
- Added: One-time Lounge hint bubbles explain the room and @mentions; the shared coach mark gains `isCoachMarkUp()`.
- Added: App manifests may declare a `[window]` table (`title_bar = "compact"`, `can_maximize = false`), carried through `app_manifest.WindowSettings`, `forward_port.py`, the registry row and `InventoryApp.window`; the onboarding checklist uses both.
- Added: `free-workspace-memory` skill around the new `workspace_memory.py` (`free`, `list [--stoppable|--json]`, `show`, `guard-order`), which replaces `memory_candidates.py`; the chat app's `GET /api/agents` now reports `kind`, `title`, `is_main_chat` and `last_engaged_at`.
- Added: The sign-in sandbox's `POST /sign-in` takes a `method` (GitHub `APP` authorizes the Imbue Studio GitHub app instead of creating a token), and `GET /health` lists `sign_in_methods`.
- Added: `connectToShell` takes an `onFocusRequest` handler (`FRAME_FOCUS_REQUEST`), and bringing the chat window back puts the cursor in the message box.

### Changed

- Changed: Built-in apps (chat, Files, Getting Started, onboarding checklist, Routines, Screen, Style Guide, Terminal, the desktop) are rebuilt on the design system's tokens and shared components; the default theme is shown as Imbue and takes the workspace colour.
- Changed: Theme contract 2: themes set the design system's colour roles and keys; `workspace-themes migrate` (run at boot) and `rename-tokens` move contract-1 themes and sources, `workspace_color` opts a theme into the workspace colour, and apps serve `/_static/workspace_color.css`. update-self re-merges design-token rename conflicts with `scripts/rename_merge.py`.
- Changed: Agents stop for the user before a first result only for five reasons (`stopping-for-the-user.md`), build the real app after the first sketch reaction (`after-a-sketch.md`), and apply finished background passes without approval unless they would remove existing records.
- Changed: The preview window is redesigned and answered from its own buttons ("Looks good, build it", "Request changes"); unbuilt sketch controls are marked `data-not-built`, sketches stay off the desktop and sharing, and `mock_frame.py` gains `close` and `status`.
- Changed: Antigravity's model picker lists the chat account's own models, fetched in the background, instead of a fixed list; a new Antigravity, Codex or Grok chat offers its account's models before its first message, and new Antigravity agents start on Gemini 4 Neon at medium effort.
- Changed: "Connect some data" (new-chat suggestion and onboarding checklist) sends the agent `CONNECT_DATA_REQUEST_TEXT` instead of showing a coach card; the `connect_data_coach` action becomes `connect_data_request`.
- Changed: On touchscreens, the chat composer's return key inserts a newline (the send button sends), and opening the soft keyboard keeps the view anchored above the composer.
- Changed: System Monitor has a new frontend; "Code checkers" becomes "Code helpers" (`POST /api/stop` kind `code-helpers`, was `checkers`), tests and code checks get a row of their own, and each Screen browser is its own item in the Workspace row.
- Changed: Workspaces update to their channel's workspace pin, `<feed>/<channel>-workspace.json`, instead of `<channel>-web.json`.
- Changed: The imbue character (rig and `ImbueCharacter`) moved from the shell to `system/libs/workspace_ui/src/character/`.
- Changed: Workspaces and the sign-in sandbox install latchkey 3.32.0.
- Changed: mngr is pinned to its `minds-v0.11.4` release, the one the 0.11.4 desktop app ships.

### Removed

- Removed: `toastClass` (use `bannerClass` with `floating`), `mock_frame.py --note`, `serve_isolated_instance.py --preview-note`, and `.agents/shared/references/freeing-memory.md`.

### Fixed

- Fixed: On tablets and foldables in the desktop layout, focusing a text box no longer flips to the phone layout and closes the soft keyboard, so text can be typed.
- Fixed: A tap on a window's Maximize or Restore control no longer leaves its size menu open; the shared `hoverTriggerAttrs` gains `opensOnTap`.
- Fixed: Codex transcripts with very deeply nested lines or non-string message text render instead of failing; a transcript watcher that fails to build is retried, and transcripts are freed when their watcher is dropped.
- Fixed: System Monitor's memory breakdown on gVisor is exact (from `/proc/<pid>/smaps`) instead of overstating multi-process programs such as Chromium.
- Fixed: Abandoning a sign-in page ends the sign-in CLI and removes its account folder at once instead of at the 15-minute deadline.
- Fixed: The theme-making skill points users to **Change theme...** on the desktop's right-click menu instead of the removed Desktop settings theme option.

### Security

- Security: The share gateway's frpc trusts only each relay's pinned certificate (it used to accept any, exposing the relay token to an on-path attacker); mismatches are reported via `is_support_needed` in `status.json`.

## [minds-v0.11.3] - 2026-12-09

The workspace side of Imbue Studio 0.11.3. An update now converts every app the workspace built to an app record, and replaces an old program file only when asked. Migrating a workspace onto a fresh one keeps its signed-in accounts, copies its deleted chats, leaves the old workspace's run state behind and runs an update's checks over what it moved. Grok Build joins the agents a chat can run on, and every running chat can be restarted from its menu. The chat app and the desktop keep running on a full disk, an idle workspace uses less CPU, pages fit a phone's screen, and the first run's provider page follows the new onboarding design.

### Added

- Added: Apps scaffolded by build-app install to a phone's home screen: the runner serves `/manifest.webmanifest` and 192/512 PNG icons (plain and maskable) rendered from `icon.svg`; the app opens standalone, or fullscreen with `DISPLAY_MODE = "fullscreen"`, with `THEME_COLOR` setting the system bars' colour.
- Added: grok 2.x agents follow the workspace's tool-call policies: `.grok/hooks/policy.json` runs `system/scripts/agent_grok_policy_guards.py` before each tool call, which runs claude's guards on it, and grok runs the stop nudge on `Stop`.
- Added: `.agents/shared/references/phone-layout.md` describes what a phone page needs (a `100svh` root, viewport tag, long-press handling, installed-app insets), and the harden pass's phone checks now test for these.
- Added: Permission cards can offer the account's own cloud connectors (claude.ai connectors, ChatGPT apps) in place of a request: "Use existing Claude connectors" turns them on workspace-wide and restarts the chat. The setting is readable and writable via the chat app's `GET`/`PUT /api/cloud-connections` (new manifest key `cloud_connections_path`) and the shell's owner-only `GET`/`PUT /api/workspace/cloud-connections`; codex follows it via `features.apps`.
- Added: Every running chat's menu, the main chat's included, has "Restart chat".
- Added: Grok Build: the image installs the `grok` 2.0.13 CLI (`system/scripts/install_grok.sh`, sha256-checked), `.mngr/settings.toml` registers a `grok` agent type, and the chat app has a `harnesses/grok` transcript reader; grok is not yet offered as a chat harness.
- Added: Disk ballast: the new `disk_ballast` service keeps 256 MiB reserved on the data disk and deletes it when free space drops below 64 MiB; `disk_headroom.full` adds `is_disk_full_error` and `DISK_FULL_MESSAGE`.
- Added: Files plays `.opus`, `.flac` and `.mkv` files in the browser's player.
- Added: `system/test_agents_md_size.py` and `system/test_skill_listing_size.py` fail when `AGENTS.md` or the skill listing outgrow what each harness reads.

### Changed

- Changed: A message sent to a chat whose agent had stopped shows "Waking up <model>…" instead of "Connecting to…" until the agent starts; the chat snapshot gains `active_agent.is_waking_up`.
- Changed: `AGENTS.md` is rewritten from 52,774 to 21,381 bytes so Antigravity (which truncates past 24,000) reads all of it; step-specific detail moves to shared references (`chat-rooms.md`, `playwright-fortress.md`, `runtime-failures.md`) and skill triggers move into the skills' descriptions, 22 of which are rewritten to the authoring guide's shape.
- Changed: An update converts every app the workspace built onto an app record (writing `app.toml` for pre-manifest apps) and does not land while one is left; `app-install migrate --replace-program-files` drops what the generated program file would not keep and lists it, and the root suite fails on an unrecorded app.
- Changed: The chat app works out the running tool call itself (`active_agent.running_tool_call`); a call left without a result when a new turn opens, or a background subagent, no longer makes the chat read as running a tool.
- Changed: The chat app and shell keep running on a full disk instead of restart-looping: `register_app` retries the registry write in the background (`register_app_now` keeps the old behavior), and refused writes answer 507 with a disk-full message.
- Changed: The bug-report collector fetches only the chats a report can keep, works to `--budget-seconds` and ships what it gathered, replaces inlined `data:` images with stubs, and withholds only the flagged records of a chat rather than the whole chat.
- Changed: The first run's provider page follows the new onboarding design, and the Google provider is shown as Gemini.
- Changed: "See what Studio can do" opens Getting Started as an ordinary window instead of splitting the desktop, and the unplaced pinned chat window is capped at 1400×1000 px.
- Changed: Refused chat renames, deletes and creates explain why in a dialog instead of a browser alert; a duplicate name is flagged inline in the name field.
- Changed: The `datalib` skill installs datalib v0.61.0, adds sources with `--ingest-only` (no render or index steps, which failed in the sandbox), and gives the setup, sync and query commands directly.
- Changed: `migrate-workspace` copies deleted chats, registers brought-over accounts with the chat app (`accounts.adopt_account`), leaves the old workspace's run scratch behind, and finishes with an update's checks over the migrated creations.
- Changed: `serve_isolated_instance.py down` refuses while a desktop window still shows the instance unless given `--close-windows` (also on `preview_app.py down`); hand-built mocks are shown through `serve_isolated_instance.py up --preview-kind mock`.
- Changed: When `notify-user` cannot deliver, agents leave the failure out of their reply instead of reporting it.
- Changed: `connect-external-service` first uses the harness's own connector tools for a service when the agent already has them.
- Changed: mngr is pinned to a commit that logs `mngr observe`'s per-poll discovery at TRACE, and the stopped Screen no longer polls `supervisorctl` every ten seconds, cutting idle log and CPU.
- Changed: mngr is pinned to its `minds-v0.11.3` release, the one the 0.11.3 desktop app ships.

### Fixed

- Fixed: On Android phones, full-height pages (the shared `base.css` body, chat, Files, Getting Started, onboarding checklist, Routines, Style Guide, the desktop and Terminal) ended 56 px below the screen's edge; they now use `100svh` in place of `100vh`/`100dvh`.
- Fixed: Scaffolded apps' pages had no viewport tag; they now set one (`width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content`) so they lay out at phone width and stay above the soft keyboard.
- Fixed: Claude chats no longer show a days-old tool call as still running when a tool result contained U+2028, U+2029 or U+0085; the chat app now reads each session record whole.
- Fixed: Two Antigravity chats with queued messages no longer deadlock the chat app when both queues change at once.
- Fixed: On a cloud machine, `read_disk_space` reads stale quota figures (older than 30 s) as full instead of as roomy.
- Fixed: A new workspace's first chat no longer shows a desktop-sent permission notice as if the user had typed it.

### Security

- Security: The secret-scan gate runs kingfisher with `--no-dedup`, so a credential found in several files is flagged in each; before, the bug-report collector could ship the unflagged copies.

## [minds-v0.11.2] - 2026-12-07

The workspace template released with Imbue Studio 0.11.2, the first 0.11 release: 0.11.0 and 0.11.1 were not released, and everything listed under 0.11.0 below ships here. This release names doorway 0.1.1, whose curl router reads the config file latchkey hands curl, so a request an agent marks for Chrome impersonation gets it on a machine that runs the doorway.

### Changed

- Changed: This release names doorway 0.1.1 in `system/config/doorway.toml`. That version carries latchkey-curl-shims v0.8.1, whose curl router reads the config file latchkey hands curl, so a request an agent marks for Chrome impersonation gets it on a machine that runs the doorway. A workspace's update to this release asks its machine for 0.1.1 before it changes anything in the workspace, and a pool host baked from the release's tag has it installed.
- Changed: mngr is pinned to its `minds-v0.11.2` release, the one the 0.11.2 desktop app ships.

### Fixed

- Fixed: Codex chats explain a pause a skill causes in the user's terms instead of naming, linking or quoting the `SKILL.md` behind it, which showed the user a dead link.

## [minds-v0.11.0] - 2026-12-07

The workspace template released with Imbue Studio 0.11.0, the release that brings Imbue Studio to the browser. A workspace now holds its own settings, sets up its own backups and arms its own updates on the release channel it follows, and its shell serves the routes that the desktop app and the web manage it through, so both act on it the same way. A workspace's update brings its machine's doorway to the version the release names (0.1.0) before it changes anything in the workspace, and the template carries the sign-in sandbox through which the web signs a workspace in to a service that offers only a browser sign-in.

### Added

- Added: The shell serves workspace routes under `/api/workspace/...` for status, sharing, profile, timezone, updates and update settings, backups, suggestions, apps, wallpaper and `chats/<chat id>/message`, which Imbue Studio on the desktop and on the web call in place of the commands the desktop ran inside the workspace; `workspace_routes_api.json` describes them, and each release's copy is frozen under `workspace_routes_api_frozen/` so that later templates keep serving what released clients call. The share gateway admits the web client's page to them, and serves visiting agents' commands and files itself (`POST /_agent/run`, `/_agent/files/read`, `/_agent/files/write`).
- Added: `GET /api/workspace/sharing` returns `grants_revision`, and `PUT /api/workspace/sharing/grants` with `expected_revision` is refused with `409 GRANTS_MOVED` when the grants changed since (`share_grants.replace_grants` raises `GrantsMovedError`), so saving a workspace's sharing grants cannot undo another client's change.
- Added: A workspace manages its own updates and backups. The `update-self-dispatch` cron line is written at every boot, `PUT /api/workspace/update/settings` stores the release channel and the owner's hours, the dispatcher arms the channel's version within them, and `GET /api/workspace/update` answers a derived state (`activity`, `run`, `schedule`, `allowed_actions`, ...); the supervised `backup-setup` program creates the repository and `restic.env` for the destination named by `PUT /api/workspace/backups/destination`, and the backup routes show run status, start a backup, set the interval, list snapshots and download one as a zip. A new workspace's profile, timezone, update settings and backup destination arrive in `$MNGR_HOST_DIR/initial_data.json`, applied once at boot by `apply-initial-data`.
- Added: `system/libs/auth_sandbox`, the sign-in sandbox through which Imbue Studio on the web signs a workspace in to a service that offers only a browser sign-in, with the Spotify, Garmin Connect and Strava latchkey plugins; the Screen gains a gate mode for it. The boot registers an owner-only `machine` origin (now a reserved app name) for the workspace's doorway, and provider sign-in in a browser opens the provider's page in a new tab.
- Added: `update-self` asks the workspace's machine to install the doorway version the release names in `system/config/doorway.toml` before applying (`update_self.py update-machine`), and stops the update, changing nothing, when the machine does not take it; a release that names none asks nothing of its machine.
- Added: After an update or rollback, `update-self` runs `mngr upgrade` on stopped agents and has restarted chats' mngr-written files rewritten (the chat interrupt route's `upgrade_agent_files`); `upgrade_agents = false` in the new `system/config/updates.toml` turns this off.
- Added: `update_self.py stage-shared-prose --ref <ref>` stages `.agents/shared/` from the target release, and `update-self` reads its shared prose from there instead of the workspace's older tree.
- Added: `update_self.py retired-names --base <ref> --target <ref>` lists commands and skills an update removes or renames, and the update worker rewrites or reports the user's creations that use them.
- Added: `app-install` (`system/libs/app_install/`) registers apps the agent builds or installs, with a record in `system/config/apps/<name>.toml` and supervisord programs and skill links generated from `app.toml` (`add`, `regenerate`, `check`, `list`, `uninstall`, `migrate`, `install <url>`, `update <name>`, `verify`, `link`, `reference`); build-app's scaffolder and update-self use it.
- Added: `app.toml` can declare how an app runs and what it needs (`version`, `verified_template`, `[run]`, `[[services]]`, `[[permissions]]`, `[llm]`, `[environment]`, `[[dependencies]]`, `[[adaptation]]`, `[publish] exclude`) and extra ports (`[[ports]]`, `{port:<name>}`); `load_manifest` now warns on and ignores unknown keys unless `ManifestReadMode.STRICT`.
- Added: The app SDK (`imbue-app-sdk`, `imbue.app_sdk`) holds the request guard, route helpers, API document and request identity; every built-in app imports it, and `app_schema` and `workspace_layout.identity` now only re-export it for older apps.
- Added: `publish-app` skill and `app-install publish` (`compare`, `set-version`, `assemble`, `push`, `record`, `visibility`) publish one app to its own GitHub repository, private unless asked otherwise; publishing requires a `LICENSE`, refuses on found secrets, and moves the app's skills into it and onto the released `imbue-app-sdk` where one fits.
- Added: `install-app` and `update-installed-app` skills install a published app from its repository URL and bring in newer versions over the workspace's changes.
- Added: `POST /api/chats/first-chat-handover` and `app-install install --hand-over-to-first-chat` hand an app installed at workspace creation over to the workspace's first chat, with `/install-app <url>` as its first message.
- Added: `github-sync` keeps each linked app's private dev repository (`<name>-dev`, created by `app-install link`) current; `github-sync sync-app <name>` does it for one app without workspace sync, and `github-sync status` reports each app's state.
- Added: Getting Started's catalog lists published apps (`app:<name>` shelf entries and an "All apps" row) with "Add to this workspace" and "Create a new workspace with this"; `catalog/new-tab-templates.json` gains `apps`.
- Added: Routines can live inside an app (`system/apps/<package>/routines/`, `routines add --app`); such a routine can only be rescheduled or toggled, and the Routines app names its app and offers "Back to the app's schedule" (`DELETE /api/routines/<id>/schedule`).
- Added: A chat whose agent stopped mid-turn (memory shed, crash or kill) gets a new `interrupted` status: it shows as failed in the chat list and tray, with a banner and a Resume button; a routine run in that state fails at once instead of waiting out its time limit, and `update-self` leaves such chats alone.
- Added: Images a Codex agent generates show in the chat and open full size with a download button.
- Added: Files shows Markdown files (`.md`, `.markdown`) formatted like a GitHub README, with working in-document and cross-file links; Edit still opens the plain text.
- Added: The Screen ends `playwright-cli` sessions that were replaced, whose browser stopped, or idle for 30 minutes, and `screen.browser_session.driven_browser` gives scripts a session that is cleaned up on exit; the phone bar gains a text field whose Send waits until keys reach the Screen (keeping them in the field if they can't go out), and Clear field and Backspace keys.
- Added: The System Monitor sampler records the five largest memory holders every ten minutes and memory stretches (85%+ for a minute) with their peak holders; explorer-plan analytics now collects these and other machine readings.
- Added: `validate_skill.py` enforces the new skill authoring guide (`docs/system/skill_authoring_guide.md`) with `size`, `reachability`, `depth`, `paths`, `contents` and `boundary` checks, run over built-in skills by `system/test_skills.py`; failing skills carry `exempt-checks` in their frontmatter, and `--stamp` (run by `update-self` and the migration flows) exempts a user's existing skills instead of restructuring them.

### Changed

- Changed: A new workspace opens its own welcome chat at first boot; `POST /api/chats/seed` and `system/scripts/seed_welcome_chat.py` are removed, and a seed's `context` no longer reaches the first agent.
- Changed: A message sent to a chat from outside it (launcher, Getting Started tile, `workspace-layout open chat --launch`) while its first agent is starting is delivered to that agent instead of being left unsent in the composer.
- Changed: The shell keeps a client per person signed in on a browser rather than per browser, so switching accounts in one browser no longer lands someone on another person's desktop or shares their window layout; `POST /api/browsers/<browser_id>/arrive` replaces `POST /api/clients/<client_id>/arrive` and returns `client_id`, `GET /api/browsers/<browser_id>/client` is new, and `ClientIdentity` gains `getBrowserId`.
- Changed: Workspace-scope grants no longer add keys to `~/.ssh/authorized_keys`; an old `wsvisit` that signs requests to owner-exec can no longer run commands or touch files and prints a reinstall notice.
- Changed: `update-self` with no version named updates to the workspace's release-channel version (`data/.state/update-apply/channel-version.json`) instead of asking the desktop app for its version.
- Changed: Major restructure of `update-self`: SKILL.md is a short checklist with detail in references (`update-self-worker.md` becomes `references/worker.md` plus `references/worker/`); its worker now checks the workspace's own package locks on a clean pull, reports a test that fails without the merge as pre-existing instead of holding `done`, and cleans its worktree before reporting.
- Changed: `AGENTS.md` and the app skills follow the new app model: build-app links a new app when GitHub sync is on, a skill built for an app is taken into it only when published, and a GitHub request is read as one of an app's own repository, whole-workspace sync or publishing, never turning one on for another.
- Changed: `build-app` and `update-app` are rewritten as short numbered checklists (SKILL.md under 14 KB each) with detail in references; `build-app` now asks for approval once, at the mock, instead of first proposing a plan and waiting.
- Changed: Major skill restructure: `harden-worker` moved from `.agents/shared/worker/` to `.agents/skills/harden-worker/`; `crystallize-creation`, `update-creation`, `heal-creation`, `harden-worker`, `launch-task` and `fetch-process-show` are restructured with their shared references; references used by several skills moved into `.agents/shared/references/` (including new `review-gates.md`, `apply-exit-codes.md`, `apps/` and `harden-lead.md`), where `lead-proxy.md` and `harden-contention.md` are split into cores plus subdirectories; and `interactive-delivery.md` and the `dealing-with-the-unexpected` skill were deleted.
- Changed: The `crystallize-creation` skill tells the chat agent to offer a reusable version of work it just did by hand when the user will do it again.
- Changed: The `agentic-browser-fleet` command is renamed `browser` and its skill `use-browser`, with no alias (`uv run --no-sync browser <verb>`); browser nudges are wrapped in `<use-browser>`, and the chat still shows old `<agentic-browser-fleet>` nudges as a chip.
- Changed: The `manage-routines` skill no longer changes the workspace's timezone on its own; it tells the user when the computer's zone differs and sets it only on request, through Imbue Studio's workspace settings route.
- Changed: `submit-upstream-changes` adds the changelog entry CI requires and waits for green CI before reporting the PR ready.
- Changed: The `datalib` skill installs datalib v0.58.0 (was v0.55.0), which renames the sync runner to `datalib-pipeline` with verb subcommands (`datalib-pipeline sync <data_root> <step>`; `datalib-dag` is gone), adds Markdown (Local), Google Drive folder and Discord sources, a Library card and a Google method on `contacts`, speeds up search over a large library, re-keys the Claude Code raw store on first start, lets `datalib-pipeline reset` and `free-disk-space` run while the Datalib app runs, turns contacts groups into labels, and holds agent suggestions until approved.
- Changed: The `datalib` skill and the Datalib app use `data/.mirrored-data` as the data root (was `data/.skills/datalib/Default`); the libraries folder and the launcher's move of old stores into `Default` are gone.
- Changed: The `datalib` skill covers a workspace's first datalib use and checking a synced copy is complete before answering from it, deferring per-source details to `datalib-step help agent` and `datalib-step help <type>`.
- Changed: Claude chats tell progress updates from reasoning with mngr_claude's common-transcript rule, matching `mngr transcript`.
- Changed: Codex and Pi chats keep the agent's reply to a message sent mid-task visible instead of folding it into a progress step.
- Changed: Opening a chat shows its messages sooner, especially on a remote workspace.
- Changed: New Codex agents load only the plugins enabled in `[agent_types.codex]`, no longer the signed-in ChatGPT account's plugins or Codex's built-in skills.
- Changed: Dictation always runs the 8-bit speech model on WebAssembly; the WebGPU path and the `workspace-voice:device` override are removed, so a failed GPU load no longer makes every later dictation launch re-download the 251 MB full-precision model.
- Changed: The chat composer lines up with the agent's message bubbles (phone layout too), and a reply's suggestion line reads "Disable" and "Hide", naming each in full in a tooltip.
- Changed: The first run's provider page opens its dialogs as white cards like Imbue Studio's first-run sign-in, has a smaller Next button, and leaving it (Next or Skip) focuses the chat's message box.
- Changed: The chat's default desktop shortcut is in focus mode: double-clicking Chat on a new desktop brings up the existing chat window instead of opening another; existing shortcuts keep their mode.
- Changed: A desktop icon's right-click menu has a "Default" row whose submenu sets what double-clicking does ("Open last used" or "Open new"); the one-off rows read "New window" and "Open last used".
- Changed: Share in a window's title bar and window menu uses Studio's outlined forward-arrow icon (`shareIcon()`), with tighter spacing.
- Changed: Files draws PDFs itself with PDF.js (`pdfjs-dist` 6.5.438) in a sandboxed frame, with page navigation and zoom; this also fixes PDFs showing a blank page inside Imbue Studio.
- Changed: A dropped Screen picture keeps its last frame in view under a "Reconnecting to the screen" line instead of an opaque "Connecting" overlay.
- Changed: mngr is pinned to a public export of its main branch, which carries the `start_agent_for_delivery` the chat app's sends now call and the `stream_snapshot` reading of only the reply Claude is still writing.
- Changed: Latchkey is bumped to 3.30.1 (was 3.22.1) and Claude Code to 2.1.331 (was 2.1.323).
- Changed: The `system/` frontends build with Vite 8.3.8 (was 6.4.3), bundled by Rolldown and minified by Oxc; the default browser target is now Chrome/Edge 111, Firefox 114 and Safari 16.4.
- Changed: The pinned `imbue-common` no longer installs `boto3`, `sentry-sdk` or `cryptography`.
- Changed: An invalid user id or participant key raises the SDK's `InvalidIdentityValueError` (re-exported from `workspace_layout.errors`) instead of `InvalidLayoutValueError`.
- Changed: `app-manifest select-tests` no longer has a user app's test run do the shared `system/` npm install and build.
- Changed: The `datalib` skill is no longer dark-launched: agents use it by default for the user's history in a supported service and for apps over such data, and report datalib problems through Imbue Studio's built-in problem report without the user's data.
- Changed: `lead-proxy.md`: only the user's reply to a `final-creation` gate's question approves it; an earlier go-ahead or unrelated message is never relayed as a yes.
- Changed: The `datalib` skill installs datalib v0.59.0 (was v0.58.0): the Library tree holds every source, applet and Manage plus a Home for folders and links; a new Annotations app takes labels, stars, picks and comments (including contacts' labels); people from connected services get cards under People; a Granola source is added; images in messages and documents are saved; and each step reaches the network only with `network = "any"` in its config entry, which the app adds to existing configs. An existing v0.58.0 copy is upgraded in place on first start.
- Changed: This release names the doorway it was released with: `system/config/doorway.toml` says `version = "0.1.0"`, the doorway's first release. A workspace's update to this release asks its machine for that version before it changes anything in the workspace, and a pool host baked from the release's tag has it installed.
- Changed: mngr is pinned to its `minds-v0.11.0` release, the one the 0.11.0 desktop app ships.

### Removed

- Removed: The in-workspace owner-exec daemon (`owner-exec.conf`, `run_owner_exec.sh`, `install_owner_exec.sh`), `system/scripts/provision_backups.py`, and `reconcile_authorized_keys` with its helpers in `share_grants.agent_grants`; `setup_system.sh` and the boot clean up the old binary and the `owner-exec`/`vm-exec` registry rows.

### Fixed

- Fixed: Claude chats idle over 30 days no longer lose their history: each account's `settings.json` gets `cleanupPeriodDays = 3650` unless set, and a chat whose history is already gone says so (`history_missing`) instead of opening blank.
- Fixed: A Claude chat no longer shows an earlier reply, or a pending tool call such as `Skill(name)`, as the current step's narration; the streaming preview now shows only a reply Claude is still writing.
- Fixed: Sending to a Codex chat whose agent was shed for memory relaunches it instead of failing with 503 until restarted by hand.
- Fixed: Moving a chat to another model no longer leaves its previous agent running.
- Fixed: A chat left on screen (for example on a sleeping laptop) no longer counts as in use for memory shedding; only messages, key or pointer presses and turns do.
- Fixed: A chat owed its window keeps it across a chat app restart (`owed` list in `auto_opened_chats.json`).
- Fixed: Codex chats no longer leave a finished step unchecked when the agent changed steps alongside other work.
- Fixed: Codex agents read all of `AGENTS.md`: `project_doc_max_bytes` is raised to 65,536, so instructions past the default 32 KB cutoff are no longer dropped.
- Fixed: Stopping an Antigravity chat or switching it to another provider no longer fails with "'AntigravityHarnessSession' object has no attribute '_handed_back_tokens'".
- Fixed: Opening a chat whose Claude session file is missing no longer rescans the account's whole `projects/` tree repeatedly, which took 9-18 seconds or timed out on large workspaces.
- Fixed: Markdown in chat no longer makes the conversation scroll sideways: wide tables scroll in their own box, unbreakable URLs wrap, and raw-HTML audio/SVG is capped to the column width.
- Fixed: A workspace framed by Imbue Studio on the web follows the account the page is signed in as after switching accounts (`imbue_expected_user_id`; `/_health` returns `user_id`), instead of keeping the previous account's session.
- Fixed: The list of connected people no longer gets stuck out of date when a profile loads as someone arrives or leaves, and someone briefly shown as gone reappears as soon as their window checks in.
- Fixed: The roster no longer lists the owner a second time as an invited address.
- Fixed: An app scrolling content into view no longer shifts the whole desktop out of place.
- Fixed: Maximizing, fullscreening or restoring a window no longer leaves its size menu open over the moved window's controls.
- Fixed: A file's page in Files shows its real size on first open instead of "0 bytes".
- Fixed: Capitals and shifted symbols typed from the Screen's phone keyboard arrive as typed (`A`, `!`), not as their unshifted keys (`a`, `1`).
- Fixed: `update-self`'s apply reinstalls `system/node_modules` when they lag `package-lock.json`, not only when missing, so a build or rollback no longer fails on a dependency the lockfile added.
- Fixed: `use-template` and `update-installed-template` merge the fetched commit by hash, so the scratch-worktree merge no longer fails on an unknown `FETCH_HEAD`.
- Fixed: `tk ls`, `tk list`, `tk edit` and `tk query` no longer fail with `Unknown command`: the build and the `ensure_tk_on_path.sh` SessionStart hook now put tk's plugins on PATH, repairing existing workspaces too.
- Fixed: The `datalib` skill, its install script and the Datalib launcher use `/home/user` instead of `$HOME`, so an agent shell (`HOME=/root`) no longer writes configs the Datalib app can't read or installs a second copy of the binaries.
- Fixed: `render_grants` quotes per-app scope names outside ASCII letters, digits, `-` and `_`, which used to produce an invalid grants file.
- Fixed: The worker launcher's dirty-tree check and `app-manifest select-tests` no longer miss uncommitted files hidden by excludes or untracked-file settings from outside the repository; their refusals say to commit the user's unsaved files too, never hide them.
- Fixed: A message typed into the launcher field is no longer lost when its send fails: the text stays until the shell takes it, and a send no app took (such as a 502 just after the machine starts) is retried for up to a minute.
- Fixed: A chat whose agent is still starting no longer reads stopped, so it isn't offered "Restart chat", its first turn isn't marked stopped, and a skill routine run in it no longer fails with "The agent stopped before it finished."

### Security

- Security: A new GitHub repository (published template, published app or dev repository) is used only after GitHub confirms the requested visibility.
- Security: The share gateway refuses minting an invite or revoking a grant with a session cookie from another origin's page.

## [minds-v0.10.8] - 2026-11-30

Documents that Imbue Studio owns the workspace shell's client id, and adds a test that the shell runs a client id Imbue Studio wrote before it booted. No behavior change.

### Not yet summarized

The desktop interface contracts (`docs/system/blueprint/desktop-interface/contracts.md`, section 1) now say that Imbue Studio owns the shell's client id: it keeps one per shell hostname and writes it under `si-client-id` before the shell boots, in a frame the Studio page frames directly whose origin label is the shell's. Renaming the key, keeping the id elsewhere, replacing a stored id, changing the shell's label, or nesting the shell in another frame would make every Studio window a new client. The workspace app model's contracts and `ClientIdentity.ts` point at that rule where they define the client id, and a `ClientIdentity` test checks that a stored id is run as-is under that key.

## [minds-v0.10.7] - 2026-11-23

This release polishes the first run and the show-around tour: the provider page can remove a connected account, system apps no longer show Share in their title bar, the Onboarding checklist and its pointers read more clearly, next-step suggestions get more time to think, and the tour's Getting Started window and title-bar cards sit where they no longer cover what they point at.

### Added

- Added: The first run's provider page can remove a connected account (Remove asks first; removing the last brings back Skip), and its dialogs wear the page's cream look.
- Added: `workspace_layout`'s `InventoryApp` gains `system`, true for apps that are part of the workspace itself (false from an older shell).

### Changed

- Changed: System apps (Chat, Terminal, Files, Getting Started, the onboarding checklist, etc.) no longer show Share in their title bar; their window menu still offers it.
- Changed: Next-step suggestion generation may think for 20,000 tokens (was 4,000) and has 120 seconds (was 60).
- Changed: The Onboarding checklist page is headed "Click to learn more" with an arrow on each clickable entry, and the connect-data pointer reads "Just ask your agent to connect anything!".
- Changed: `first-run-onboarding`'s "Describe what you want to make" reply asks what's annoying or tedious in the user's digital life, with an example.
- Changed: mngr is pinned to its `minds-v0.10.7` release, the one the 0.10.7 desktop app ships.
- Changed: The Screen's `test_installing_is_reported_until_the_unit_is_satisfied` test is marked flaky.

### Fixed

- Fixed: "See what Studio can do" opens Getting Started on the desktop's left half with the chat on the right, so the tour no longer covers it.
- Fixed: Tour and coach cards about the title bar's Settings and Share controls sit under its right end, where those controls are.

## [minds-v0.10.6] - 2026-11-22

This release carries chat suggestions (clickable replies after an agent's answer, and onboarding steps on a chat nobody has written in), a first conversation that opens on a short welcome with three start suggestions, the Onboarding checklist app the show-around tour ends on, a full-window provider sign-in page on a first run, long pastes as attachments, dictation that loads its speech model on demand, and compressed pages on a shared workspace.

### Added

- Added: A paste of at least 4,000 characters or 80 lines into the chat composer becomes a `pasted-text-N.txt` attachment, stored in the chat's own folder, with "Paste as text" to undo it.
- Added: A message holding dictated words carries a `<dictation-note>` telling the model that parts may be misheard; the chat's bubbles, notifications and titles leave it out.
- Added: The template has a root `CHANGELOG.md` and `UNABRIDGED_CHANGELOG.md`, with one `## [minds-v<version>] - <date>` section per release; update-self's what's new shows the target's sections newer than the workspace's release, plus `[Unreleased]`.
- Added: A message handler's `reload_when_raised` flag (beside `show`) makes the shell send a `refresh` layout op when its show raises a window already at the handler's `show` page.
- Added: `preview_app.py up --private` boots a preview with no window, for an agent to drive on its loopback port.
- Added: `memory_candidates.py` reports how much free memory is left before the memory guard acts (`shed_line_kib` / `room_kib` in its JSON).
- Added: `workspace_ui` exports `sendFailureKindOf`, which reads a send-failure kind reported by the chat app.
- Added: An image open in Files zooms with a pinch or Ctrl+scroll and pans by dragging while zoomed.
- Added: A first-run workspace opens for its owner on a full-window "Your own cloud computer, any AI" provider sign-in page (reported to Imbue Studio as `minds:first-run-provider-step`, embed contract v17); leaving it with a provider connected starts the Main chat's agent, which waits for the user's first pick or message; the first provider connected there is pinned as the default, so connecting a second one doesn't move the first conversation.
- Added: A command routine's run gets `ROUTINES_TRIGGER` (`scheduled` or `manual`); `manage-routines` says how a skill run reads its own trigger.
- Added: `app_manifest.built_assets.send_built_asset` serves an app's frontend build, caching content-hashed scripts and styles as immutable; the shell, chat, Files, Routines and style guide use it.
- Added: A shared workspace compresses the pages, scripts, styles, JSON and SVGs its apps serve (zstd or gzip); over a phone's connection the main script shrinks to about a third.
- Added: `workspace_ui` exports `reportProviderChooserOnScreen`, `IS_CHAT_ROOT_FOCUS_ACCEPTED` and contract v17's `FIRST_RUN_PROVIDER_STEP` and `FIRST_RUN_EXIT_COVER_MS`; `announceReadyToEmbedder` takes `reportsProviderChooserOnScreen`.
- Added: After an agent's reply, the chat suggests two or three clickable replies above the composer, generated by a mid-sized model (Sonnet for Claude, the newest "terra" for Codex) on the chat's own account; not on Pi, Antigravity or OpenCode, in chat rooms, or in agent-started chats (`GET /api/chats/<chat-id>/suggestions`, `suggestions_updated` push).
- Added: A chat nobody has written in offers the owner up to three onboarding steps not yet done (second chat, Studio on a phone, build an app, connect data; `GET /api/suggestions/new-chat`); clicking one points a coach mark at where to do it.
- Added: The owner can turn either kind of suggestion off from a link beside it (chat settings `is_next_step_suggestions_enabled`, `is_new_chat_suggestions_enabled`; `PUT /api/settings/suggestions`).
- Added: A new workspace's first chat opens on a short welcome with three start suggestions ("Describe what you want to make", "Get ideas for what to make", "See what Studio can do"), answered by the new `first-run-onboarding` skill; the ideas path asks about the workspace and the user's apps with in-message pickers.
- Added: Onboarding checklist app (`onboarding-checklist`, port 8070), listing the four onboarding steps with check marks and showing where each is done; the tour opens it at its end, and it has no desktop shortcut.
- Added: `onboarding_activity` library: one-way markers under `data/.state/onboarding_activity/` for what the owner has done, and the four onboarding items with when each is done.
- Added: A focused window's title bar offers Share, which asks Imbue Studio to open the app's share settings; the window menu's Share row is now offered for every app that is not internal, including chat and terminal. The Classic Mac and Windows 2000 themes hide the title-bar control.
- Added: Page messages `shell:show-coach-card` (a card under an Imbue Studio chrome control or out of the agent's avatar), `shell:agent-working` and `shell:first-conversation-step`; `shell:handshake` gains `opensWorkspaceSettings` and `showsCoachMarks`; `workspace_ui` gains a `CoachMark` component, and `embed.ts` gains `OPEN_WORKSPACE_SETTINGS` (embed contract v18) and the `coachMark` of `minds:open-share-settings` (v19).
- Added: Manifest key `seeds_shortcuts = false` keeps an app's shortcuts off the desktop while the launcher still lists it.

### Changed

- Changed: Dictation's mic shows whether the speech model must load first, shows the load with a progress label, and starts dictating when it ends; a loaded model is shared across the workspace's pages.
- Changed: `workspace_voice`'s `Dictation` no longer loads the speech model (its `loading` state and `onProgress` are gone); the new `speechModel.ts` (`getSpeechModels()`) manages loads, and `probeEngineDownload` says whether the model is already on the device.
- Changed: Dictation on a phone or tablet runs Moonshine Tiny on WebAssembly instead of Moonshine Base, and holds the screen wake lock (granted with `uses_microphone`) so the screen stays on.
- Changed: Clicking or scrolling a background window reaches its page directly and raises it in the same press (touch screens still raise first), and a window comes forward whenever focus lands in its page.
- Changed: A window pulled out into its own Imbue Studio window no longer leaves a ghost on the desktop; its taskbar entry offers "Show" and "Bring back to desktop", and `is_ghost_hidden` now only says the placement is minimized.
- Changed: Switching a chat to another provider is faster, as the old agent stops while the new one is created. The switch reports its progress on one line in the conversation, and the chat reads as the new agent once the switch has landed.
- Changed: Deleting or renaming a chat updates the chat list and window title at once.
- Changed: Files and Routines are declared system apps (`system = true`).
- Changed: `AGENTS.md` tells chats to reply before the background test gate finishes, and to run long commands in the background and carry on with other work.
- Changed: Claude hooks name their scripts from `${CLAUDE_PROJECT_DIR}` rather than the shell's current folder.
- Changed: The `datalib` skill installs datalib v0.55.0, which drops qmd for datalib's own search index, adds Cowork tasks and a Baby Connect source, and lets a person mute problem rows.
- Changed: A chat left idle for eight hours is now shed first under memory pressure, ahead of browser tabs: its band rises linearly from 560 at one hour idle to 1000 at eight, and Chromium's processes are remapped to 910–960.
- Changed: `oom_priority.bands` keeps the chat policy in the `CHAT_STAGES` and `CHAT_ENGAGEMENT` tables and the browser band in `BROWSER`; `SHARED_BROWSER` is now 960 and `CHAT_AGENT_STALE_CEILING` is removed.
- Changed: The resource gauge warns by default when CPU averages 90% or more over five minutes, shown on the taskbar's CPU bar with no notification; short bursts no longer count.
- Changed: update-self's `resume-chats` restarts and messages only chats that were busy when paused, the apply stops its own idle worker before merging, and a pre-flight boot stopped by the memory guard is named in the failure.
- Changed: `preview_app.py`, `mock_frame.py` and `serve_isolated_instance.py` refuse to register a window from a git worktree, and a preview's default title is `<App> (preview)`.
- Changed: Skills, hooks and docs that pointed at `CLAUDE.md` for agent instructions now point at `AGENTS.md`; `migrate-workspace` ports an old workspace's instruction edits into `AGENTS.md`.
- Changed: The OOM drill (`oom_priority/bin/oom_drill.py`) uses the shed policy's own bands by default, stops the Screen's desktop and watcher before its run and restarts the watcher after; the oom_priority README has a policy change run it.
- Changed: The `datalib` skill has the agent check how a sync ended before answering from the store, size a source's `since` to the data the user wants kept (`refresh_every_minutes = 0` for on-demand refresh), and answer mechanical questions with SQL via `datalib-doltlite -readonly`; Linear is listed as a gateway source.
- Changed: With nothing signed in, the provider chooser belongs to the chat list: it opens as soon as the list is on screen, even before any chat exists, and stays open across chat changes, and the empty list offers "Choose a provider" instead of creating "Chat 1".
- Changed: `POST /api/focus-chat` without a `chatId` shows the chat list as it stands, and the shell announces `reportsProviderChooserOnScreen` and forwards the chat list's `minds:provider-chooser-on-screen` (embed contract v16).
- Changed: mngr is pinned to a commit that carries embed contract v17.
- Changed: `AGENTS.md` tells agents to say anything the user must read at a step boundary rather than mid-step, where it folds out of sight.
- Changed: The show-around tour waits until the first conversation's scripted replies are done, starts when any page reports an agent working (so on every harness), and records `is_finished`; its last card opens the Onboarding checklist.
- Changed: `build-app` sets the `app_build_started` onboarding marker, and `update-self` builds the Onboarding checklist's frontend too (eight bundles).
- Changed: mngr is pinned to its `minds-v0.10.6` release, the one the 0.10.6 desktop app ships.

### Removed

- Removed: The Claude Stop hook that made the agent `cd` back to the repo root before ending its turn.
- Removed: Imbue Studio notifications when the memory guard stops a program; the tray's resource card still lists the stopped programs.
- Removed: The `vm-exec-register` one-shot and `system/scripts/register_vm_exec.sh`; a `vm-exec` registry row from before stays, unused.

### Fixed

- Fixed: Claude chats show the progress updates Claude 5 models write between tool calls, which were dropped as thinking and sometimes held the turn's reply.
- Fixed: Committing an input-method (IME) composition with Enter no longer sends a half-composed message or saves a half-typed name; `workspace_ui` exports `isHandledByInputMethod`.
- Fixed: Automatic chat titles longer than 40 characters are no longer thrown away, leaving "Chat N"; the model is asked for a shorter title, and a long one is cut at a word.
- Fixed: Hovering the floating chat avatar shows "Chat" instead of the open chat's name.
- Fixed: The oom_priority revival notice is no longer missed when a session resumes with its shell in a subfolder.
- Fixed: A chat's first message is no longer lost when Claude is slow to start: a held send refused for a reason that can clear is retried, and one that still fails goes back to the composer with "Couldn't send your message".
- Fixed: An isolated instance or preview booted from a git worktree runs over copies of the user's live app data and secrets instead of an empty store.
- Fixed: Clicking a link to a file already open in Files reloads its window, so a rewritten file shows its new content.
- Fixed: The `crystallize-creation`, `heal-creation` and `update-creation` skills start their ticket with a standalone `tk start`, so the tk-standalone hook no longer rejects their ticket block.
- Fixed: A newly built app's harden pass can run its browser tests: `build-app`'s scaffold gives the app's test environment Playwright and pytest-timeout.
- Fixed: Preview and UI-sketch frames load their app on a shared workspace; `preview_wrapper_server.py` takes `--apps-file` and reads the service's registered origin label.
- Fixed: A Claude browser sign-in retries with a fresh callback port, up to three in all, when the port is already in use, instead of dropping to the paste-a-code flow.
- Fixed: On a workspace whose mngr host dir is not `/home/user/.mngr` (Modal keeps it at `/mngr`), the System Monitor names chats and attributes their processes, terminals get the agent environment, and the apt hook refreshes the environment record; each now reads `MNGR_HOST_DIR`.
- Fixed: The agent's answer to a message sent mid-task, or while a step is open, shows as a message instead of folding into a step as its passing caption.
- Fixed: A remark the agent makes just before closing a step no longer folds into that step when its first `tk close` was refused, and the refused call no longer shows as a failed command.
- Fixed: Dragging or resizing a window no longer makes the desktop flicker: windows behind ones that stay put stay paused, and the dragged window gets its own compositor layer.
- Fixed: On a phone, the workspace no longer flashes its home screen before opening on a window, and reconnects at once after the phone wakes instead of after up to 30 seconds.
- Fixed: Scheduled routines run on a host whose mngr host dir is not `/home/user/.mngr` (Modal's `/mngr`): the tick's cron entry sets `MNGR_HOST_DIR` and `with_agent_env.sh` reads it.

## [minds-v0.10.5] - 2026-11-17

This release carries two fixes. `build-app` no longer gives a new app port 8091, the Screen's video server port, and an update moves an existing app off 8090 or 8091. Installing frontend dependencies on Linux x64 no longer fails when onnxruntime-node's CUDA download answers 404.

### Fixed

- Fixed: `build-app` no longer gives a new app port 8091, the Screen's video server port, which broke the Screen and the agent browser; an update moves an existing app off 8090 or 8091.
- Fixed: Installing frontend dependencies (image builds, update-self) no longer fails on Linux x64 when onnxruntime-node's CUDA download answers 404; the new `system/.npmrc` skips that download.

## [minds-v0.10.4] - 2026-11-13

The taskbar tray gains a resource gauge that warns when disk, memory or CPU runs short, and update-self restarts idle chat and background agents when an update changes what their harness loaded at start. Tray speech bubbles now show only a chat's notifications and messages that mention the viewer, and the harnesses move to newer versions, with Fable 5.2 and its fast mode in the model bar. Fixes cover Codex chats losing their fast-mode speed, messages with pasted binary content failing to send, the memory guard stopping apps during large backups under runc, and `migrate-workspace`; paramiko moves to 5.0.1 for a security fix.

### Added

- Added: A resource gauge in the taskbar tray warns when disk, memory or CPU runs short, sends an Imbue Studio notification that opens System Monitor on that resource, and tells claude and codex agents through the `system/scripts/agent_resource_notice.sh` prompt hook. Its bars and warning levels are set from "Resource gauge..." on the desktop menu.
- Added: update-self restarts the workspace's idle chat and background agents when an update changes what their harness loaded at start (`update_self.py agent-restart-verdict`, `restart-agents`, `restart-self`), and names the busy ones it left running.
- Added: The chat app's interrupt route (`POST /api/chats/<id>/interrupt`) takes `only_if_idle` and `keep_queue`, and `message_chat.py --interrupt` restarts a chat's agent through it.

### Changed

- Changed: Tray speech bubbles show only a chat's notification to the user and messages that mention the viewer. The notify-user script also posts each notification as a bubble, the agent's turns in its own chat are no longer posted to the tray, and `BubblePost` and the `bubble` push carry a `kind` (`message` or `notification`).
- Changed: Clicking the agent's avatar in the tray shows the pinned chat window on the chat it holds instead of switching it to the main chat.
- Changed: Harness binaries move to Claude Code 2.1.323, Codex 0.169.0, OpenCode 1.19.5 and the Antigravity CLI 1.5.8. The model bar's Fable entry is now Fable 5.2, with fast mode.
- Changed: mngr is pinned to its `minds-v0.10.4` release, the one the 0.10.4 desktop app ships.
- Changed: The `datalib` skill installs datalib v0.54.1: each message of a document renders on its own with its sender's time, and plain-text email shows as typed.
- Changed: Chat agents act on hook feedback without mentioning it to the user.

### Fixed

- Fixed: Codex chats keep the speed their fast-mode setting asks for; the agent terminal no longer undoes it when it attaches or after a restart.
- Fixed: A message holding pasted binary content no longer fails to send: the composer drops NUL characters.
- Fixed: Under runc the memory guard counts unmapped file cache and reclaimable slab as headroom, so a backup of a large tree no longer gets the workspace's apps and the backup itself stopped every hour.
- Fixed: The `migrate-workspace` skill no longer copies the old workspace's share identity, and recreates chats with their harness, account and work folder.

### Security

- Security: paramiko moves to 5.0.1 (CVE-2026-44405) through a root-project override.

## [minds-v0.10.3] - 2026-11-09

In shared workspaces, a visitor is no longer put on someone else's desktop or in viewing mode on their own, "Stop viewing" says why when it cannot act, and the roster and presence heartbeat answer within the chat app's time limit. In chat, a message sent during a provider switch no longer briefly disappears, the status row no longer jumps above the message that started the turn, and sender names no longer stay as they were when the page loaded. An app's crystallize pass now also checks the app on a phone and reviews what visitors can reach when it is shared, and the `imbue-studio` skill creates a new workspace where and as large as the agent's own unless asked otherwise.

### Added

- Added: Chat pages report when they are actually on screen (`minds:chat-on-screen`, embed contract v15; the shell announces `reportsChatOnScreen`), so Imbue Studio keeps its wash over a new workspace until the welcome chat appears.
- Added: An app's crystallize pass checks the app on a phone (touch, no sideways scroll, a committed phone-sized browser test) and reviews what visitors can reach when it is shared (request guard, owner-only secret routes, safe rendering of visitor content, an access log when visitors can change things); the worker's `done` report gains `Phone:` and `Sharing:` lines.

### Changed

- Changed: Pinned mngr (`pyproject.toml`, `uv.lock`) to the `minds-v0.10.3` release, the one the 0.10.3 desktop app ships.
- Changed: The `imbue-studio` skill creates a new workspace where and as large as the agent's own (`launch_mode`, `cloud_account`, `instance_type`, `disk_gb`) unless the user asks otherwise, rather than at the API's defaults; it finds the agent's own workspace by its primary agent's id, and lists connections with Studio's new `GET /api/v1/workspaces/cloud-accounts`.
- Changed: A person with no name, email or arrival is shown as "Guest" (`workspace_layout.roster.UNNAMED_PERSON_DISPLAY_NAME`) in the roster and chat instead of their raw account id.

### Fixed

- Fixed: A visitor's desktop made before minds-v0.10.0 reading as the workspace owner's, which put the visitor in viewing mode on their own desktop; on its first start after the update the shell gives each such desktop back to its visitor.
- Fixed: A visitor whose recorded desktop id now names someone else's desktop landing on that desktop; they get a fresh one on arrival.
- Fixed: "Stop viewing" silently doing nothing when the workspace did not answer or the viewer had no desktop of their own to go to; it now shows a toast saying why.
- Fixed: `GET /api/roster` and the presence heartbeat exceeding the chat app's two-second limit while re-fetching profiles; they now answer from the profile cache and refresh it in the background.
- Fixed: A message sent during a chat's provider switch briefly disappearing from the page while the switch delivered it.
- Fixed: The status row ("Thinking…", a running tool) jumping above the message that started the turn before that message reached the conversation.
- Fixed: Chat sender names staying as they were when the page loaded; an unfamiliar author name now re-reads the roster.
- Fixed: An update's pre-flight check leaving the shell's state and presence files in the workspace's source tree, so the next update refused to run over uncommitted changes; the check now keeps them in a scratch directory.

## [minds-v0.10.2] - 2026-11-09

This release pins mngr to its minds-v0.10.2 release and fixes two Screen problems. x64 Screen image builds and first-boot installs no longer fail on a checksum mismatch after the Fortress download was re-uploaded upstream, and the Screen no longer re-grants control to a session that has just returned it, which dropped the next person's first input.

### Changed

- Changed: Pinned mngr (`pyproject.toml`, `uv.lock`) to the `minds-v0.10.2` release, the one the 0.10.2 desktop app ships.

### Fixed

- Fixed: x64 Screen image builds and first-boot installs failing with a SHA256 mismatch after upstream re-uploaded `fortress-v156-linux-x64.tar.gz`; the pin now follows the new asset (same Chromium binary).
- Fixed: The Screen re-granting control to a session that had just returned it, which dropped the next person's first input; the service now ignores neko's echoes of its own host changes, and take and return wait for the lease to reach neko before answering.

## [minds-v0.10.1] - 2026-11-09

The chat gains on-device dictation and a new layout for the agent's side, with every reply in a bubble and tool calls on a timeline between them, and backups now respect the account's Imbue Cloud storage quota. Built-in code calls the workspace's own Python in-process instead of spawning it, a test asks for a stated reason for every launch of the workspace's own code, and new dependency versions are picked up only once they are two weeks old. Fixes cover a container that docker restarted on its own coming back with only sshd running, copy and paste with the Screen, desktop CPU use and message sending. The shell and built-in apps now refuse requests a browser marks as coming from another origin's page, so a page shown in the workspace's own browser can no longer act as the owner.

### Added

- Added: Dictation in the chat's composer: a mic button (Cmd/Ctrl+Shift+M) turns speech into text on the user's own device, with a speech model the browser downloads and keeps (new `system/libs/workspace_voice` library; an app's `uses_microphone` manifest key hands the microphone to its frames).
- Added: `run-on-users-computer` skill: only on an explicit request to run something on the user's own computer, the agent asks through Imbue Studio's remote-execution approval (a "This computer" permission card); everything else runs in the workspace.
- Added: Backups respect the account's Imbue Cloud storage quota: over quota a tick prunes to free space instead of backing up, a store refusal for lack of space is reported as `quota_exceeded`, and the System Monitor shows "Out of backup storage".
- Added: A notification when a chat cannot reply because its AI account is signed out; clicking it opens the chat.
- Added: An app can declare several default desktop shortcuts (`[[default_shortcut]]`), and the Screen offers both Screen and Browser. `AppManifest`, the registry entry and `GET /api/inventory` carry a `default_shortcuts` list in place of `default_shortcut`.
- Added: `build-app` shows a new app inside a "UI Sketch" frame noting what is not real yet, until the app reads its real data (`mock_frame.py up|refresh|down`).
- Added: `disk_headroom` library and `uv run --no-sync disk-headroom` command: the space the workspace can still write, including a cloud machine's disk quota. The System Monitor's disk view, the caretaker's disk check and `serve_isolated_instance.py --copy` use it.
- Added: A guard on every harness blocks a command that waits on a foreground `sleep` of 5 seconds or more, pointing the agent at a background command or a short poll loop.
- Added: `run_in_background.py --waiter` for a wait that is safe to restart: it runs in a low-shed OOM band and is restarted if shed while its agent still runs. The built-in skills' waits use it.
- Added: Usage signals for the explorer analytics collection: the shell records `window_opened` and `window_input` client-activity events, and the share gateway writes per-minute request counts. The gateway also keeps a header-stripped per-request access log, which is never collected.

### Changed

- Changed: The workspace's mngr is pinned to the `minds-v0.10.1` release.
- Changed: The agent's side of the chat follows the multiplayer-chat layout: its name and face once per stretch of output, every reply in a bubble, tool calls and steps on a timeline between the bubbles, and bash-mode commands on the user's side.
- Changed: A reply the agent is still writing streams in under the step it belongs to rather than below the chat.
- Changed: Chats and the avatar count an agent whose turn has ended while its background work still runs as working, not stopped or idle (chats created after the update).
- Changed: The chat's avatar floats over the windows by default on a screen with no saved placement; the update moves every screen's saved avatar placement into the taskbar once (`clients.json` version 3), and a later choice sticks.
- Changed: Send-failure notices say what happened in the chat's own words, Force is now Restart, and "Sent again" comes from the chat app, so it shows in every window and after a reload.
- Changed: Attachments show under the message without a "See attachment here:" label, and a just-sent image shows at once, in a placeholder sized to the image while it loads.
- Changed: `connect-external-service` reaches an MCP server through latchkey (an OAuth sign-in through latchkey's `mcp` login flow, or a custom service with a key) and no longer runs a published MCP server package in the workspace.
- Changed: The `datalib` skill installs datalib v0.52.0: read state lives only in a store's `read_marks` table, the `fsindex` source type is now `file_inventory`, and search's `tab=` and `--tab` are gone.
- Changed: Latchkey is bumped to 3.22.1.
- Changed: The main chat is never paused or stopped to free memory, since the chat app restarts it at once: `run-status stop-chats --agent` refuses it and `memory_candidates.py` leaves it out.
- Changed: `system/test_python_launch_rules.py` fails every launch of the workspace's own code and every import-path edit unless a `# own-process:` or `# import-path:` marker gives a reason, and an update restructures user code that fails it.
- Changed: Built-in code calls the workspace's own Python in-process instead of spawning it. The app registry writer moved into the new stdlib-only `system/libs/app_registration` library, so `app-manifest` depends on it and an update relocks user packages; host_backup's `env_record_capture_completed` event carries `error_message` in place of `exit_code` and `stderr`.
- Changed: Type-check ratchets run `ty` 0.0.87, and the routines library's `Duration.count` is renamed `Duration.amount`.
- Changed: The root project, scaffolded apps and migrated user packages carry a two-week dependency cooldown (`[tool.uv] exclude-newer = "14 days"`, requiring uv 0.10 or later).
- Changed: The System Monitor's disk breakdown counts `/var/cache/user` under Package caches and adds a "Chats, logs and settings" row for the home folder.
- Changed: A theme's `--desk-window-radius` must be a `px` length from 0 to 32px.

### Removed

- Removed: `mcpc` is no longer installed or used; an existing workspace keeps its install and the connections made with it.

### Fixed

- Fixed: A workspace container that docker restarted on its own (an out-of-memory kill, a daemon restart, a VM reboot) relaunches its services through a container start hook instead of coming back with only sshd running.
- Fixed: Copy and paste between the user's computer and the Screen works over a shared link, text copied from a terminal or editor pastes, and clicking into the Screen no longer prompts for clipboard access.
- Fixed: A workspace updated off the old browser app no longer keeps a broken Browser shortcut: shortcuts of an app that is no longer registered are removed from every desktop.
- Fixed: The roster lists people a workspace-level email-domain grant admitted ("Here through <domain>"), and names a granted account that has not arrived yet instead of showing its id.
- Fixed: A busy desktop no longer holds the browser above 100% CPU or flickers: hidden and fully covered windows stop rendering, and minimized windows keep their size and scroll position.
- Fixed: A message whose send got no answer is no longer reported as failed or delivered twice, and a message refused by an expired sign-in is sent again once the account signs back in.
- Fixed: In a shared workspace, a queued or held message shows under its sender instead of as the viewer's own with a raw `[from: <name>]` prefix.
- Fixed: A shared workspace with many open chats no longer stalls the chat service with memory-priority passes.
- Fixed: Scrolling to the bottom of a chat while the agent writes stays there, and a growing message box no longer makes the transcript jump.
- Fixed: A Claude agent's streamed reply no longer repeats earlier text with a "Ran N shell commands" summary attached.
- Fixed: ChatGPT sign-in no longer asks the user to turn on OpenAI's removed "device code sign-in" setting.
- Fixed: An app that stops when no window shows it gets its full 60 seconds again after each restart, so `build-app`'s restart no longer stops it while its page loads.
- Fixed: The launch-rules test no longer flags a workspace with exactly one crystallized skill, and a migrated app's type check no longer fails on the built-in skills' imports.

### Security

- Security: The shell and the built-in apps (datalib's server already requires its own token) refuse a request a browser marks as coming from another origin's page, and treat a request with no identity header as the owner's only from loopback (`app_schema.request_guard`); the Screen's Chromium also blocks pages' requests to loopback. A page shown in the workspace's own browser can no longer act as the owner.
- Security: `use-ai-integration` always writes its Anthropic key snapshot to `data/.secrets/anthropic.env`; run from another directory, it could land in a git-visible file whose diff, key included, Claude Code records in the session transcript.

## [minds-v0.10.0] - 2026-11-02

Workspaces become multiplayer: a roster and a taskbar tray show the people and the agent, chats show who said what, people talk in chat rooms and mention each other, and each desktop belongs to a person. The new Screen app streams a Linux desktop into a workspace window and replaces the browser app. Python packaging is reworked: skills and scripts are uv projects, built-in apps share one venv while user-built apps, services and libs get their own, and Python 3.12 is the floor, so local workspaces from before 2026-09-14 need `migrate-workspace` instead of an update. New Lima VMs boot an image with a kernel CVE fix, and the gcp and azure create templates no longer forward `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` and `GH_TOKEN` into the workspace.

### Added

- Added: The Screen app: a streamed Linux desktop (neko, XFCE) in one workspace window, with a control lease people and agents share, sizing to the controller's window, phone touch input, clipboard and file drop, the `screen` command and `use-screen` skill, and stream relaying through the share gateway for visitors.
- Added: Multiplayer presence: the shell's roster (`GET /api/roster`) and a taskbar tray of the people and the agent, with hover cards, activity status and speech bubbles for new messages.
- Added: Chats know who said what: a message from anyone but the owner reaches the agent as `[from: <name>] <text>` and is drawn under the sender's name and picture.
- Added: Chat rooms (chats among people with no agent, the new `room` agent type), `@` mentions of people, the agent and other chats, and a "Lounge" room that clicking a person drafts a mention into.
- Added: Desktops belong to people: a desktop `owner`, a "Manage Desktops" overview in place of the desktop switcher, and read-only viewing of another person's desktop from their card.
- Added: A "Chat about this app" balloon in every window's title bar opens the app's own chat beside the window; the standard title bar now centres the icon and title.
- Added: Rebindable keyboard shortcuts, saved for the account or for one workspace, from the backdrop menu's "Keyboard shortcuts..." dialog; apps declare their actions under `[[keybindings]]` in `app.toml`.
- Added: A `FULLSCREEN` window state (`workspace-layout place --state fullscreen`) and Imbue Studio's immersive mode.

### Changed

- Changed: Python packaging overhaul: `system/scripts` and each skill's Python (`.agents/skills/<name>/python/`) are uv projects run from their module paths, one-offs use `uv run --no-sync`, and programs exec from `.venv/bin` instead of under `uv run`; an update migrates a workspace's own skills per `update-self/references/python-packaging-migration.md`.
- Changed: Built-in apps run from the one workspace venv instead of per-app uv tools, and user-built apps, services and libs are standalone uv projects with their own lock and venv (`build-app` scaffolds them so; an update converts existing ones).
- Changed: Every `.venv` is a symlink to a directory beside the uv cache rather than a ~512 MB copy on the workspace volume, and update-self's apply syncs a fresh venv and switches the link at restart.
- Changed: Python 3.12 is the workspace floor; local workspaces from before 2026-09-14 (system Python 3.11) can no longer update in place and need `migrate-workspace`.
- Changed: Fortress upgraded from v151 to v156; it replays human cursor motion, so a click that moves the pointer takes up to about a second.
- Changed: The chat resends a message once when mngr cannot confirm it arrived (marked "Sent again"), and retries an agent that is not ready or unreachable before showing a failure.
- Changed: The chat app answers as soon as it starts and shares one file watcher across chats, cutting the threads each viewed chat cost.
- Changed: Idle compaction shows its `/compact` on the "Compacting while idle" chip rather than as a user message, and it no longer counts as a turn.
- Changed: The workspace timezone comes from `data/.state/user_timezone`, written once at create, instead of a boot-time fetch from the desktop, and the backup-verification-off flag lives in the workspace (`verification_disabled` in `data/system/backup.toml`).

### Removed

- Removed: The browser app; the browser is now a launch path of the Screen (`workspace-layout open https://...`), `agentic-browser-fleet` keeps its verbs, and an update keeps existing browser profiles and tabs.

### Fixed

- Fixed: A message sent to a Claude chat while it is starting is no longer reported as possibly unsent, or lost when the agent's process exits before recording it.
- Fixed: Switching between chats no longer leaves the transcript blank and scrolled to the top.
- Fixed: The chat file watcher no longer leaks a thread and drops a watch when the OS refuses to start a thread.
- Fixed: Bug reports from large workspaces no longer lose their whole archive by overrunning the collection budget.
- Fixed: `routines migrate-cron` converts cron lines with shell syntax into working routines, and carries over the state of jobs that never ran on minds-v0.8.7 (still under `system/data/.state/jobs/`).

### Security

- Security: New Lima VMs boot the Debian 13 `20261026-2643` image, which carries the CVE-2026-98432 kernel fix.
- Security: The gcp and azure create templates no longer forward `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` and `GH_TOKEN` into the workspace's host env.

## [minds-v0.9.5] - 2026-10-30

A chat agent can now launch a coding agent in the user's own repository or directory with the new `launch-custom-agent` skill, Codex, Pi and Antigravity replies show while they are being written, and a Style Guide app catalogues the workspace design system. Fixes stop the OOM prioritizer from shedding an unrelated process, such as the chat app, that reuses an agent's process id, stop the Claude shoulder tap from dropping a queued message, and stop taps on a phone's text fields from zooming the shell. The share gateway's access log no longer records query strings, so visitors' sign-in tokens no longer land in it.

### Added

- Added: `launch-custom-agent` skill and `custom` create template, so a chat agent can launch a coding agent in the user's own repo or directory that runs without the workspace's chat instructions yet appears as a chat in Imbue Studio.
- Added: Codex, Pi and Antigravity replies show in the chat while they are being written, as Claude replies already do.
- Added: Style Guide app (`system/apps/style_guide`), one page cataloguing the workspace design system's tokens, icons and components in the active theme; it does not start at boot (`supervisorctl start style-guide`).

### Changed

- Changed: Pinned mngr (`pyproject.toml`, `uv.lock`) to the Imbue Studio 0.9.5 release, the one the 0.9.5 desktop app ships.
- Changed: The `datalib` skill installs datalib v0.48.0 (from v0.46.0), which fixes Slack syncs failing on truncated replies, broadens Notion sources and search, and lets an agent propose contacts for the user to confirm in the contacts card's new Review tab.
- Changed: Bug reports withhold only the files the secret scan flags rather than their whole group, and blank credentials in URL query strings before scanning.
- Changed: `build-app` serves the look-and-feel mock from the scaffolded app and shows pictures of the design in chat only when the user asks for them.
- Changed: The chat list shows no mark for idle or stopped chats; a stopped chat's row stays dimmed.
- Changed: On a phone, the bottom bar steps aside while the soft keyboard is up.
- Changed: `memory_candidates.py` reports anonymous memory (`anonymous_kib`) instead of summed `VmRSS`, which read 2-10x high under gVisor, and adds `--free-memory`.

### Fixed

- Fixed: Chat creates, renames and routines no longer fail during an update while the new `.mngr/settings.toml` is live but mngr is not yet reinstalled: supervised programs run with `MNGR_ALLOW_UNKNOWN_CONFIG=1`, which takes effect from the update after this one.
- Fixed: The OOM prioritizer and System Monitor count a registered pid as an agent's only while it is still the process that registered, so an unrelated process that reuses the pid, such as the chat app, can no longer be tagged and shed as an abandoned chat; every live process of a chat (e.g. codex's TUI and app-server) is now re-tagged.
- Fixed: The Claude shoulder tap no longer silently drops a queued message when its cancel lands on the turn that had already absorbed it; it sends its recovery nudge instead.
- Fixed: The provider chooser retries a failed provider-list load for about 15 seconds before showing "Could not load providers", so a brief connection drop no longer strands a new user on that screen.
- Fixed: Signing in to Google (Antigravity) no longer lets agy's background updater replace the workspace's pinned `agy`.
- Fixed: Tapping a text field on a phone no longer zooms the shell in (pinch-zoom no longer works in the home-screen app or Android Chrome).
- Fixed: The Routines pages scroll again.

### Security

- Security: The share gateway's access log no longer records query strings, so share sign-in tokens, which carry the visitor's email, no longer land in `share-gateway.log`.
