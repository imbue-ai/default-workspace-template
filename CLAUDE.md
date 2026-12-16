@AGENTS.md

Notes that apply only to Claude go in this file, not in `AGENTS.md`, which every harness reads.

# Memory

Use Claude's built-in memory system. Your memory directory is `/home/user/workspace/data/memories` (i.e. `data/memories/` in the repo, configured via `autoMemoryDirectory` in `.claude/settings.json`). The other harnesses in this workspace read and write the same folder.
Save a note in the same turn, before your reply, when: the user asks you to remember something; the user gives a standing instruction or corrects how you work ("from now on", "always", "never"); what the user says contradicts a saved note (change that note, don't add a second one); or the user tells you a lasting fact about themselves or their work that a later chat would need and that no file in the workspace holds, even when they only mention it in passing. Don't save what only matters to the task at hand, anything time-limited (a one-off, this week's special), what the workspace's files or apps already record, secrets, or sensitive personal details the user didn't ask you to keep. Add a new note's line to `MEMORY.md` by appending it, and change an existing line in place; never write the whole index back from an earlier read, because other chats add lines to it. When you save or change a note, say so in one short plain sentence in your reply, and never say something is saved unless you wrote it.
`autoMemoryDirectory` must be this absolute path. A repo-relative value like `data/memories` is silently ignored and Claude falls back to `~/.claude/projects/<slug>/memory/`, so `MEMORY.md` never loads; a `~`-rooted value follows the chat's `HOME`, which is `/root` on Lima and Modal workspaces.
Memory is gitignored (everything under `data/` is). It survives container loss via the restic `host-backup` service, which snapshots the whole home tree.
