`memory_candidates.py` becomes `workspace_memory.py`, one command for every question about memory:

- `free` prints the free memory line (was `--free-memory`).

- `list` prints everything holding memory, largest first, with whether each could be stopped and why not: the main chat, the services agent, the critical apps and workspace services, and the processes nothing started, which it used to leave out. Shared memory, the files in `/tmp` and a System row close it, so it adds up to the memory in use.

- `list --stoppable` prints what could be stopped in two groups: what interrupts nothing and takes nothing off the screen, then the apps and browser a window shows. What is in use (a busy chat or worker, a test run, the browser while an agent drives the Screen) is left out, and `list` says why. Each chat and worker shows when it was last engaged with; a recently used one is no longer hidden. `list --json` prints the whole report; each section carries what is not a candidate as `others`.

- An agent's code helpers (its language servers, KIND `code-helpers`), and its test runs and code checks (`pytest`, `pyright`, `mypy`, `ruff`, `ty`, each with everything under it), are rows of their own. The Screen's row holds its service and the stack it starts, and is never offered, since stopping it ends the browser and everything else on it.

- `show <pid or name>` prints one process, or one chat, app, service or browser with its processes.

- `guard-order` prints the processes in the order earlyoom would stop them, by its own score.

The command reads every agent from the chat app's `GET /api/agents` instead of running `mngr list`, reading `main_chat.json` and the background-task markers, and keeps no table of agent states or idle threshold of its own. A source it cannot read leaves the rows it would have decided listed as unknown instead of dropping them.

The command stops nothing: the README's "Workspace memory" section says how to stop each kind of row. New `oom_priority.owners` reads what the chat app and the Screen report, and new `oom_priority.stopping` holds the rule for what may be stopped, what not while it is in use, and what never. New `app_registry.is_stoppable_app` holds the rule for which apps the listing offers. New `oom_priority.processes` holds the process reader and the rule for who each process belongs to, and in what role, moved from the System Monitor so both use one; `bands.SCREEN_STACK_PROGRAMS` names the Screen's stack once. `registry.agent_ids_by_pid` keys the agent registry by pid for every reader that walks `/proc` (the memory command, the resource sampler and the System Monitor). `oom_priority.meminfo` gains `read_smaps_memory` and `is_tmpfs` and loses `read_process_anonymous_kib`: the resource sampler reads a process's anonymous memory through `oom_priority.processes` too.
