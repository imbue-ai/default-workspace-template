#!/usr/bin/env bash
set -euo pipefail
# Usage recorder for Antigravity (agy, the Gemini harness). It prints nothing, so agy's status row
# stays as it would be; its job is writing the agent's usage (context fill, plan quota) to
# usage_state.json, the harness-neutral file the chat's usage meter reads (see
# system/apps/chat/imbue/chat/usage_state.py), as system/scripts/claude_status_line.sh does for claude.
#
# agy allows one statusLine command and mngr's lifecycle script owns it; mngr runs the agent's own
# statusLine (from agent_types.antigravity.settings_overrides in .mngr/settings.toml) from that script
# with the same JSON payload on stdin. agy fires it on every state change (several times a second
# while it works), so this writes only when the figures change.
#
# The payload's figures (agy 1.5): ``context_window.used_percentage`` (0-100), and ``quota``, an
# object of named windows, each ``{"remaining_fraction": 0-1, "reset_time": ISO 8601, ...}``. A
# quota named ``*-weekly`` is the chat's ``seven_day`` limit (``*-daily`` -> ``1_day``,
# ``*-monthly`` -> ``30_day``); any other name is kept as agy gives it. Quotas that share a window
# stay apart as ``<window>:<agy name>`` (two ``*-weekly`` quotas: ``seven_day:gemini-weekly`` and
# ``seven_day:flash-weekly``), so a reader still knows each one's window. agy reports no cost.
#
# ``observed_at`` is when the quota was learned: a change to the context fill alone keeps the earlier
# stamp, so an idle agent's old quota never passes for a fresh one across the account. One jq per
# run does all of it (the previous file is read with a builtin and passed in), plus an mv on change.

if [[ -z "${MNGR_AGENT_STATE_DIR:-}" ]]; then
    exit 0
fi

FILE="$MNGR_AGENT_STATE_DIR/usage_state.json"
PREVIOUS=""
if [[ -f "$FILE" ]]; then
    read -r PREVIOUS < "$FILE" || true
fi

# Empty output: no figures in the payload, or the same figures as the file already holds.
USAGE=$(jq -c --arg previous "$PREVIOUS" '
  def window: if test("weekly$") then "seven_day"
              elif test("daily$") then "1_day"
              elif test("monthly$") then "30_day"
              else . end;
  {
    context_used_pct: (.context_window.used_percentage? // null),
    session_cost_usd: null,
    limits: ([(.quota // {}) | objects | to_entries[]
              | select((.value | type) == "object" and (.value.remaining_fraction | type) == "number")
              | {name: .key,
                 key: (.key | window),
                 used_pct: (((1 - .value.remaining_fraction) * 10000 | round) / 100
                            | if . < 0 then 0 elif . > 100 then 100 else . end),
                 resets_at: (.value.reset_time // null
                             | if type == "string" then (sub("\\.[0-9]+"; "") | try fromdateiso8601 catch null)
                               else null end)}]
             | [.[].key] as $keys
             | map(.key as $key
                   | (if ([$keys[] | select(. == $key)] | length) > 1
                      then .key = (if $key == .name then .name else "\($key):\(.name)" end)
                      else . end)
                   | del(.name)))
  }
  | select(.context_used_pct != null or (.limits | length) > 0)
  | ($previous | try fromjson catch null) as $old
  | if ($old | type) == "object" and ($old | del(.observed_at)) == . then empty
    elif ($old | type) == "object" and $old.limits == .limits and ($old.observed_at | type) == "number"
    then . + {observed_at: $old.observed_at}
    else . + {observed_at: (now | floor)} end' 2>/dev/null) || true
if [[ -z "$USAGE" ]]; then
    exit 0
fi

TMP="$FILE.tmp.$$"
# A run killed between the write and the move would leave its tmp file behind. The trap removes it on
# a signal; a later run removes any tmp file older than the file itself, one a killed run left (a run
# still in flight wrote its tmp after the file last changed, so it is newer and is left alone). rm
# runs only when there is something to remove.
remove_tmp() {
    if [[ -e "$TMP" ]]; then
        rm -f "$TMP"
    fi
}
trap remove_tmp EXIT
trap 'exit 143' TERM INT HUP
for stale in "$FILE".tmp.*; do
    if [[ -e "$stale" && -e "$FILE" && "$stale" != "$TMP" && "$stale" -ot "$FILE" ]]; then
        rm -f "$stale"
    fi
done
if printf '%s' "$USAGE" > "$TMP" 2>/dev/null; then
    mv -f "$TMP" "$FILE"
fi
exit 0
