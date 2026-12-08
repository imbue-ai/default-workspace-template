---
name: free-workspace-memory
description: Use when the workspace is low on memory or slowing down, when the memory guard stopped ("shed") a command, chat or agent, whether yours or one an agent reports to you, or when the user asks what is using memory or what could be stopped. Lists what holds memory, measured the way the guard does, and frees it only with the user's approval.
metadata:
  author: imbue
---

# Freeing workspace memory

The workspace has a fixed amount of memory, and a memory guard (earlyoom) stops the most
expendable processes when it runs low. When it sheds something -- a command of yours, a worker's
test command, a worker itself -- the workspace ran short, and the next heavy command is likely to
be shed too. Memory is the user's to spend: you find what could be freed and let them choose. You
never stop anything on your own.

One command does every measurement here, the way the guard measures. Use its figures and no
others: `ps`, `top`, `free` and `/proc/meminfo` read several times wrong in a workspace.

1. **List what could be stopped.**

   ```bash
   python3 system/services/oom_priority/bin/workspace_memory.py list --stoppable
   ```

   The first line is the free memory the guard decides on, and how much of it is left before the
   guard starts stopping processes (it acts at a share of the total, not at zero). Under it are
   two groups, each largest first:

   - **Can be stopped**: chats and workers with nothing in progress, a chat's code helpers (the
     tools it starts to understand code, which come back when it needs them),
     apps no window shows, and the browser while no window shows the Screen. Each chat and worker
     says when it was last used. The main chat is never listed.
   - **On screen now**: apps and the browser a window shows.

   What is in use is not listed: a chat or worker mid-turn or waiting on a background task, a
   chat's tests and checks, and the browser while an agent is using the Screen. Stopping one would
   interrupt that work. A line starting `unknown:` means a group may be missing rows, not that it
   is empty.

2. **Offer the first group to the user.** In plain language: the workspace ran low on memory and
   something was paused (when that is what happened), how much is free, and each thing in the
   group with what it is, when it was last used, and how large it is next to the others. Put the
   ones unused the longest first: a chat used a minute ago can be stopped too, but the user more
   likely wants the one nobody has opened in hours. Name each as the user knows it (the chat's
   title, the app's name, "the browser"), never by its process or program, and give sizes as
   "about". Say that a stopped chat comes back by itself the next time they send it a message.
   Ask which, if any, to stop. Never pick for them, and never offer the chat they are talking to
   you in.

   Bring up the second group only when the first does not free enough, or the user asks, and say
   that a stopped app's window stays open, and the app starts again as soon as that window
   reloads.

3. **Stop only what they approve**, each by the KIND and NAME its row carries, the way the rest of
   the workspace expects (`system/services/oom_priority/README.md`, "Workspace memory", says why
   each goes this way):

   - `chat`: `mngr stop <NAME>`. Its next message starts it again.
   - `worker`: `uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py stop --name
     <NAME>`, which stops the workers under it too and marks them stopped on purpose, so their
     lead does not restart them.
   - `code-helpers`: the System Monitor's own stop for them, `POST /api/stop` with
     `{"kind": "code-helpers", "id": "<agent_id>"}` at the `system-monitor` app's address
     (`resolve_app_url("system-monitor")`), where
     `<agent_id>` is the `agent_id` of the row's entry under `agents.roles` in `list --json`. While
     no window shows the System Monitor, the first request only starts it and answers 503: ask
     again after the `Retry-After` seconds it gives. The chat starts them again when it needs them.
   - `app`: `supervisorctl stop <NAME>`. Opening the app starts it again.
   - `browser`: the Screen service's `POST /browsers/<NAME>/stop`, at the `screen` app's address
     (`resolve_app_url("screen")` from `imbue.app_sdk.apps`). It keeps the browser's tabs.

   Then read what is free now, and tell them:

   ```bash
   python3 system/services/oom_priority/bin/workspace_memory.py free
   ```

4. **Answer whoever reported the shed.** For a worker waiting on a `question` gate, reply that it
   can rerun, or to wait if nothing was freed and memory is still falling. If the user declines to
   stop anything and memory stays low, tell them plainly that the checks are paused until memory
   frees up; do not tell the worker to skip them, since memory pressure is never a reason to skip a
   test gate.

Run this once per shed report or request, not on a schedule: listing is cheap, but every offer is a
question the user has to stop and answer.

## When the question is only what is using the memory

The same command answers, and nothing needs stopping:

```bash
python3 system/services/oom_priority/bin/workspace_memory.py list                  # everything, largest first
python3 system/services/oom_priority/bin/workspace_memory.py show <pid or name>    # one process, or one chat (with its code helpers and tests), app or browser
python3 system/services/oom_priority/bin/workspace_memory.py guard-order           # what the guard would stop next
```

`list` adds up to the memory in use, and says of each row whether it could be stopped and why
not. `show` takes a pid, or the NAME or TITLE a row carries. `guard-order` is of single processes:
the guard stops one process at a time, not a whole chat or app.
