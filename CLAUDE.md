@AGENTS.md

Notes that apply only to Claude go in this file, not in `AGENTS.md`, which every harness reads.

# Memory

Use Claude's built-in memory system. Your memory directory is `/home/user/workspace/data/memories` (i.e. `data/memories/` in the repo, configured via `autoMemoryDirectory` in `.claude/settings.json`). The other harnesses in this workspace read the same folder.
`autoMemoryDirectory` must be this absolute path. A repo-relative value like `data/memories` is silently ignored and Claude falls back to `~/.claude/projects/<slug>/memory/`, so `MEMORY.md` never loads; a `~`-rooted value follows the agent's `HOME`, which is `/root` for some agents on Lima and Modal workspaces.
Memory is gitignored (everything under `data/` is). It survives container loss via the restic `host-backup` service, which snapshots the whole home tree.
