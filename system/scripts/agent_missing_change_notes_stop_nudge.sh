#!/usr/bin/env bash
# Stop hook (claude, codex) and pi's settled handler: when this turn's commits change an app, a skill or Studio
# and have no note for the Changes app, tell the agent which, once, so it writes them before stopping
# (`user-changes stop-check`, system/libs/user_changes). Silent otherwise.
#
# It must never jam an agent: it always exits 0, gives up after 20 seconds, and does nothing when the workspace's
# venv is missing. The harness is the first argument (claude, codex or pi); the event JSON arrives on stdin.
set -uo pipefail

repo_root="${MNGR_AGENT_WORK_DIR:-${CLAUDE_PROJECT_DIR:-$(pwd)}}"
harness="${1:-claude}"
event="$(cat || true)"

checker="${repo_root}/.venv/bin/user-changes"
[[ -x "$checker" ]] || exit 0
cd "$repo_root" 2>/dev/null || exit 0

printf '%s' "$event" | timeout 20 "$checker" stop-check --harness "$harness" 2>/dev/null || true
exit 0
