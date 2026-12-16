#!/usr/bin/env bash
set -euo pipefail
# Status line script for Claude Code. It prints nothing, so the status line row
# stays blank; its job is recording the session's live model state for the chat
# model bar, and its usage (context fill, plan limits) for the composer's usage
# meter in usage_state.json. See docs/system/blueprint/live-model-state/plan-live-model-state.md.
#
# Claude Code runs it in every claude session on each model, effort or fast-mode
# change and after each assistant message, so it uses shell builtins and spawns
# one jq per run, plus an mv only when a state file changed.

# Only inside an mngr agent (MNGR_AGENT_STATE_DIR set), and only for the
# agent's MAIN session -- a nested interactive claude in the same pane
# environment would otherwise fight over the files. The main session's id is
# recorded by mngr's SessionStart hook, which can finish after the session-start
# run; until it has, fall back to the id mngr launched claude with, so a new
# chat's model bar is filled before its first turn.
if [[ -z "${MNGR_AGENT_STATE_DIR:-}" ]]; then
    exit 0
fi
MAIN_SID=""
if [[ -f "$MNGR_AGENT_STATE_DIR/claude_session_id" ]]; then
    read -r MAIN_SID < "$MNGR_AGENT_STATE_DIR/claude_session_id" || true
fi
MAIN_SID="${MAIN_SID:-${MAIN_CLAUDE_SESSION_ID:-}}"

# Claude Code pipes a JSON payload on stdin (model.id, effort.level, fast_mode,
# session_id, context_window, cost, rate_limits, ...). jq reads it directly:
# bash's read builtin would take it one byte per syscall. select() drops it when
# no main session is recorded, when it is from another session, or when it has
# no model id, yielding empty output. Otherwise the one jq prints two compact
# lines: the model state, then the usage state (context fill, session cost and
# plan limits; every field nullable, limits without data omitted).
OUT=$(jq -c --arg sid "$MAIN_SID" 'select($sid != "" and .session_id == $sid
        and .model.id != null and .model.id != "")
    | {model: .model.id, effort: (.effort.level // null), fast: (.fast_mode == true)},
      {context_used_pct: (.context_window.used_percentage? // null),
       session_cost_usd: (.cost.total_cost_usd? // null),
       limits: [(.rate_limits // {}) | objects | to_entries[]
                | select((.value | type) == "object" and .value.used_percentage != null)
                | {key: .key, used_pct: .value.used_percentage,
                   resets_at: (.value.resets_at // null)}]}' \
    2>/dev/null) || true
if [[ -z "$OUT" ]]; then
    exit 0
fi
STATE=${OUT%%$'\n'*}
USAGE=""
if [[ "$OUT" == *$'\n'* ]]; then
    USAGE=${OUT#*$'\n'}
fi

# Write $2 to $MNGR_AGENT_STATE_DIR/$1 only on a change: the chat app reacts to
# every rewrite of these files. The tmp file carries this run's pid, so two
# overlapping runs never move each other's half-written file. Claude Code
# cancels in-flight statusline scripts: the trap removes this run's tmp file on
# a signal, and a later run removes any tmp file older than its target, one a
# killed run left (a run still in flight wrote its tmp after the target last
# changed, so it is newer and is left alone). rm runs only when there is
# something to remove, so an ordinary run still spawns nothing but jq and mv.
CURRENT_TMP=""
remove_current_tmp() {
    if [[ -n "$CURRENT_TMP" && -e "$CURRENT_TMP" ]]; then
        rm -f "$CURRENT_TMP"
    fi
}
trap remove_current_tmp EXIT
trap 'exit 143' TERM INT HUP

write_if_changed() {
    local target="$MNGR_AGENT_STATE_DIR/$1" content="$2" current="" stale
    if [[ -z "$content" ]]; then
        return 0
    fi
    if [[ -f "$target" ]]; then
        read -r current < "$target" || true
    fi
    if [[ "$content" == "$current" ]]; then
        return 0
    fi
    for stale in "$target".tmp*; do
        if [[ -e "$stale" && -e "$target" && "$stale" -ot "$target" ]]; then
            rm -f "$stale"
        fi
    done
    CURRENT_TMP="$target.tmp.$$"
    if printf '%s' "$content" > "$CURRENT_TMP" 2>/dev/null; then
        mv -f "$CURRENT_TMP" "$target" 2>/dev/null || true
    fi
    remove_current_tmp
    CURRENT_TMP=""
}

# Stamp the usage with observed_at, when the plan limits were learned. The
# limits change only when the provider answers one of this agent's requests,
# while the context fill and cost move on their own, so an unchanged set of
# limits keeps its earlier stamp: the chat takes the latest-learned limits
# across an account's agents, and a stale figure must not pass for a fresh one.
# jq prints "limits" as the last key, so everything after it is the limits
# array (and the closing brace); the stamp goes after it, as the file's last key.
stamp_usage() {
    local target="$MNGR_AGENT_STATE_DIR/usage_state.json" current="" stamp=""
    if [[ -f "$target" ]]; then
        read -r current < "$target" || true
    fi
    local body=${current%,\"observed_at\":*}
    if [[ "$body" != "$current" ]]; then
        stamp=${current##*,\"observed_at\":}
        stamp=${stamp%\}}
    fi
    if [[ -z "$stamp" || "${body#*\"limits\":}}" != "${USAGE#*\"limits\":}" ]]; then
        printf -v stamp '%(%s)T' -1
    fi
    USAGE="${USAGE%\}},\"observed_at\":$stamp}"
}

write_if_changed model_state.json "$STATE"
if [[ -n "$USAGE" ]]; then
    stamp_usage
    write_if_changed usage_state.json "$USAGE"
fi

