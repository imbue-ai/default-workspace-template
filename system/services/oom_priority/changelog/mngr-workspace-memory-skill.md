`memory_candidates.py` becomes `workspace_memory.py`, one command for every question about memory:

- `free` prints the free memory line (was `--free-memory`).

- `list` prints everything holding memory, largest first, with whether each could be stopped and why not: the main chat, the services agent, the critical apps and workspace services, and the processes nothing started, which it used to leave out. Shared memory, the files in `/tmp` and a System row close it, so it adds up to the memory in use.

- `list --stoppable` prints what could be stopped in three groups: what interrupts nothing and takes nothing off the screen, the apps and browser a window shows, and what is in use (a busy chat or worker, a test run, the Screen or its browser while an agent drives it). Each chat and worker shows when it was last engaged with; a recently used one is no longer hidden. `list --json` prints the whole report; each section carries what is not a candidate as `others`.

- An agent's code helpers (its language servers, KIND `code-helpers`), and its test runs and code checks (`pytest`, `pyright`, `mypy`, `ruff`, `ty`, each with everything under it), are rows of their own. The Screen is offered like any app, its row holding the stack its Quit ends.

- `show <pid or name>` prints one process, or one chat, app, service or browser with its processes.

- `guard-order` prints the processes in the order earlyoom would stop them, by its own score.

- `stop <KIND> <NAME>` stops one row the list offers, and `stop --force` one that is in use; the main chat, the services agent and a room's reader are refused even then.

The command reads every agent from the chat app's `GET /api/agents` instead of running `mngr list`, reading `main_chat.json` and the background-task markers, and keeps no table of agent states or idle threshold of its own. A source it cannot read leaves the rows it would have decided listed as unknown instead of dropping them.

New `oom_priority.owners` reads what the chat app and the Screen report, and new `oom_priority.stopping` holds the one rule for what may be stopped, what only when forced, and what never, and stops each kind through its owner, for `stop` and the System Monitor's Stop buttons alike. `app_registry.is_stoppable_app` is the one rule for which apps either may stop, and no longer leaves out the Screen. `supervisor_rpc.stop_program`, which the System Monitor quit apps with, is gone. New `oom_priority.processes` holds the process reader and the rule for who each process belongs to, and in what role, moved from the System Monitor so both use one; `bands.SCREEN_STACK_PROGRAMS` names the Screen's stack once. `registry.agent_ids_by_pid` keys the agent registry by pid for every reader that walks `/proc` (the memory command, `stopping`, the resource sampler and the System Monitor). `oom_priority.meminfo` gains `read_smaps_memory` and `is_tmpfs` and loses `read_process_anonymous_kib`: the resource sampler reads a process's anonymous memory through `oom_priority.processes` too.
