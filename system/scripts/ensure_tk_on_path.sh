#!/usr/bin/env bash
# SessionStart hook: make `tk` (and `ticket`) callable without the full path,
# along with tk's plugins (`ticket-ls`, `ticket-list`, `ticket-edit`, ...):
# tk runs `ls`, `edit` and `query` only as a `ticket-<cmd>` program on PATH.
# The workspace build links these into /usr/local/bin; this hook covers
# images built before that and local dev sessions, by linking each one into
# ~/.local/bin when nothing on PATH already answers to its name. A worker runs in a
# worktree under the same HOME, so a link written from there would point
# every shell in the workspace at a checkout that goes away with the worker.
set -euo pipefail

repo_root="${MNGR_AGENT_WORK_DIR:-${CLAUDE_PROJECT_DIR:-$(pwd)}}"
tk_script="${repo_root}/system/vendor/tk/ticket"

[[ -x "$tk_script" ]] || exit 0

link_unless_on_path() {
    local name="$1" target="$2" found
    found="$(command -v "$name" || true)"
    if [[ -n "$found" && -x "$found" ]]; then
        return
    fi
    mkdir -p "${HOME}/.local/bin"
    ln -sf "$target" "${HOME}/.local/bin/${name}"
}

for name in tk ticket; do
    link_unless_on_path "$name" "$tk_script"
done
for plugin in "${repo_root}"/system/vendor/tk/plugins/ticket-*; do
    [[ -x "$plugin" ]] || continue
    link_unless_on_path "$(basename "$plugin")" "$plugin"
done
