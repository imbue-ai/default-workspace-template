`memory_candidates.py` becomes `workspace_memory.py`, one command for every question about memory:

- `free` prints the free memory line (was `--free-memory`).

- `list` prints everything holding memory, largest first, with whether each could be stopped and why not: the chats mid-turn or in use, the main chat, the services agent, the critical apps and workspace services, the browser while a window shows it, and the processes nothing started, which it used to leave out. Shared memory, the files in `/tmp` and a System row close it, so it adds up to the memory in use.

- `list --stoppable` prints only what could be stopped, with the apps a window shows in a second group to be offered last. `list --json` prints the whole report; each section carries what is not a candidate as `others`.

- `show <pid or name>` prints one process, or one chat, app, service or browser with its processes.

- `guard-order` prints the processes in the order earlyoom would stop them, by its own score.

- `stop <KIND> <NAME>` stops one row the list offers, and refuses anything else with the reason the list gives: a chat through the chat app's stop route, a worker with `create_worker.py stop`, an app by quitting it through the shell (which closes its windows), a browser through the Screen service.

A source it cannot read now leaves the rows it would have decided listed as unknown instead of dropping them. New `oom_priority.stopping` stops each kind through its owner, for `stop` and the System Monitor's Stop buttons alike, and a chat's code checkers by signal for the System Monitor; `app_registry.is_stoppable_app` is the one rule for which apps either may stop; `supervisor_rpc.stop_program`, which the System Monitor quit apps with, is gone. New `oom_priority.processes` holds the process reader and the rule for who each process belongs to, moved from the System Monitor so both use one, and `registry.agent_ids_by_pid` keys the agent registry by pid for every reader that walks `/proc` (the memory command, `stopping`, the resource sampler and the System Monitor); `oom_priority.meminfo` gains `read_smaps_memory` and `is_tmpfs` and loses `read_process_anonymous_kib`: the resource sampler reads a process's anonymous memory through `oom_priority.processes` too.
