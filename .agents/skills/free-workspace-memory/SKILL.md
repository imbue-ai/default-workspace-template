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
   guard starts stopping processes (it acts at a share of the total, not at zero). A second line,
   when there is one, says what the guard stopped in the last hour. Under them are three groups,
   each with its chats and workers first, unused the longest first, then the rest largest first:

   - **Can be stopped**: chats and workers with nothing in progress, a chat's code helpers (the
     tools it starts to understand code, which come back when it needs them),
     apps no window shows, and the browser while no window shows the Screen. Each chat and worker
     says when it was last used. The main chat is never offered.
   - **On screen now**: apps and the browser a window shows. Quitting one closes its windows,
     since a window left open would start it again; opening the app again starts it.
   - **In use**: a chat or worker mid-turn or waiting on a background task, a chat's tests and
     checks, and the Screen or the browser while an agent is using it. Each row says what stopping
     it would interrupt. These stop only with `stop --force`.

   Last comes what holds the most memory but is not offered (the main chat, a service, a process
   nothing started): that answers what is using the memory, though none of it can be stopped here.
   A line starting `unknown:` means a group may be missing rows, not that it is empty.

2. **Offer the first group to the user.** In plain language: the workspace ran low on memory and
   something was paused (when the listing's second line names it), how much is free, what is using
   the most (the last table, when it outweighs the group), and each thing in the group with what it
   is, when it was last used, and how large it is next to the others. Keep the listing's order,
   unused the longest first: a chat used a minute ago can be stopped too, but the user more likely
   wants the one nobody has opened in hours. Name each as the user knows it (the chat's
   title, the app's name, "the browser"), never by its process or program, and give sizes as
   "about". Say that a stopped chat comes back by itself the next time they send it a message.
   Ask which, if any, to stop. Never pick for them, and never offer the chat they are talking to
   you in.

   Bring up the second group only when the first does not free enough, or the user asks, and say
   that stopping one closes its window, which they can open again whenever they want it. Bring up
   the third only when the first two do not free enough, and say for each what stopping it
   interrupts: a chat's work so far is kept but the step it is on stops, a stopped test run
   fails, and quitting the Screen ends the browser and everything else on it.

3. **Stop only what they approve**, each by the KIND and NAME its row carries:

   ```bash
   python3 system/services/oom_priority/bin/workspace_memory.py stop <KIND> <NAME>
   python3 system/services/oom_priority/bin/workspace_memory.py stop --force <KIND> <NAME>   # an "In use" row the user approved interrupting
   ```

   A chat or worker is stopped by ending its processes at once, the commands it was running in the
   background included, which frees its memory without costing any; an app is quit, and the
   browser stopped with its tabs kept. It refuses, with the reason, anything the list does not
   offer. Something that came into use since you listed it is refused too, with what it is doing
   now: ask the user again before you force it. Then read what is free now, and tell them:

   ```bash
   python3 system/services/oom_priority/bin/workspace_memory.py free
   ```

4. **Finish the stops**, once you have stopped everything the user approved:

   ```bash
   python3 system/services/oom_priority/bin/workspace_memory.py cleanup
   ```

   It records each stopped chat and worker the way the rest of the workspace expects (a worker as
   stopped on purpose, so its lead does not restart it), which takes some memory of its own, so it
   runs after the stops have freed some. A line starting `Could not clean up` stays for the next
   run, and the Caretaker's nightly check finishes it, once the user has let it look after the
   workspace.

5. **Answer whoever reported the shed.** For a worker waiting on a `question` gate, reply that it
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
