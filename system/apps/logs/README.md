# logs (prototype)

A prototype of a generic log viewer for the workspace: every log line in one timeline, shown exactly as each program wrote it, with one search bar for plain text search and plain-language questions, filters as tokens in that bar, a bar chart you drag across to zoom in, and each line's full original record one click away.

It does not read a live store yet. On first start it builds a frozen sample from the workspace's own records into `data/.apps/logs/snapshot/` (rebuild it with `uv run --no-sync --project system/apps/logs python -m logs.snapshot`), and adds three made-up teammates, labelled as such, to show a shared workspace.

The design decisions, the logging standard it relies on, and open questions are in `docs/system/specs/logs-viewer-design.md`; the backend research (collector, store, audit trail) is in `docs/system/specs/unified-logs-research.md`.
