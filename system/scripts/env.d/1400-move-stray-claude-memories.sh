#!/usr/bin/env bash
# env.d unit: move Claude memory notes from /root/workspace/data/memories into the workspace's
# shared memory folder (data/memories/). Notes land there when a Claude agent's HOME is /root
# and its memory path follows HOME. workspace_bare_scripts/move_stray_claude_memories.py copies
# them over without overwriting anything and renames the old folder.
#
# env.d contract: idempotent with a fast satisfied-check -- no markers.
set -euo pipefail

readonly REPO_ROOT="${ENV_CONVERGE_WORKSPACE_DIR:-/home/user/workspace}"
readonly STRAY_DIR="/root/workspace/data/memories"

if [ ! -d "$STRAY_DIR" ]; then
    echo "[env.d/move-stray-claude-memories] no memory notes under /root, satisfied"
    exit 0
fi

echo "[env.d/move-stray-claude-memories] $(python3 "$REPO_ROOT/system/scripts/workspace_bare_scripts/move_stray_claude_memories.py" --stray-dir "$STRAY_DIR" --shared-dir "$REPO_ROOT/data/memories")"
