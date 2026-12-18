#!/usr/bin/env bash
# env.d unit: sets pi's terminal mode, cache warming and built-in extensions in the home
# settings every pi agent links to, each only where the file has none, so a value the user set wins.
# The first-boot seed runs it too.
#
# pi 1.x defaults to a fullscreen UI, which leaves the agent's tmux pane none of the conversation, to
# keeping prompt caches warm with paid model requests for up to 30 minutes after each run (read from
# this file only), and to loading the mcp, codemode and tool-search built-ins.
#
# env.d contract: idempotent with a fast satisfied-check -- no markers.
set -euo pipefail

PI_AGENT_HOME="${PI_AGENT_HOME:-/home/user/.pi/agent}"
readonly SETTINGS="$PI_AGENT_HOME/settings.json"

# Each built-in extension's entry in `extensions` is `builtin:<name>`, optionally prefixed with
# `+` or `-`; one the user already names in any form is theirs.
readonly FILTER='
  (if has("tuiMode") then . else . + {tuiMode: "regular"} end)
  | (if has("cacheWarming") then . else . + {cacheWarming: "streaming"} end)
  | (.extensions // []) as $extensions
  | ($extensions | map(ltrimstr("+") | ltrimstr("-"))) as $named
  | [("mcp", "codemode", "tool-search") | "builtin:" + . | select(. as $builtin | any($named[]; . == $builtin) | not) | "-" + .]
    as $disabled
  | if $disabled == [] then . else .extensions = $extensions + $disabled end
'

mkdir -p "$PI_AGENT_HOME"
if [ -s "$SETTINGS" ]; then
    current="$(cat "$SETTINGS")"
else
    current="{}"
fi
merged="$(jq "$FILTER" <<< "$current")"

# Satisfied-check: every key is already there.
if [ "$(jq -S . <<< "$merged")" = "$(jq -S . <<< "$current")" ]; then
    echo "[env.d/pi-home-settings] pi's home settings already set, satisfied"
    exit 0
fi

printf '%s\n' "$merged" > "$SETTINGS.tmp"
mv "$SETTINGS.tmp" "$SETTINGS"
echo "[env.d/pi-home-settings] set pi's missing home settings in $SETTINGS"
