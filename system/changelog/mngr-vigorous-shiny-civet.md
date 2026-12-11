Every harness now reads the workspace's shared memory, `/home/user/workspace/data/memories/`, the folder Claude's built-in memory writes:

- Codex, pi, opencode, Antigravity and Grok chats are told in their harness prompts (`.mngr/settings.toml`) to read its index, `MEMORY.md`, at the start of a task and open the relevant notes. They only read; Claude remains the only writer.

- Claude's `autoMemoryDirectory` is now the absolute `/home/user/workspace/data/memories`. The `~/workspace/data/memories` it replaces followed the agent's `HOME`, which is `/root` for some agents on Lima and Modal workspaces, so their notes landed in `/root/workspace/data/memories`, outside the shared folder and the backup.

- At boot, `system/scripts/env.d/1400-move-stray-claude-memories.sh` moves any notes found in `/root/workspace/data/memories` into the shared folder without overwriting a note already there, adds their index lines, and renames the old folder.

- `system/scripts/harness_memory_prompt_test.py` pins that every non-Claude harness carries the same memory paragraph and that its folder is Claude's `autoMemoryDirectory`.
