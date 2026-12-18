#!/usr/bin/env bash
# env.d unit: pin pi's terminal mode, cache warming and built-in extensions in the home
# settings every pi agent reads (each agent's settings.json is a link to this file).
#
# pi 1.0 changed three defaults: the terminal UI runs fullscreen, so the agent's tmux pane
# keeps none of the conversation; prompt caches are kept warm with model requests for up to
# 30 minutes after each run, billed to the user's account; and the mcp, codemode and
# tool-search built-in extensions load. This unit keeps each of them as it was, and writes a
# key only where the file has none, so a value the user set wins. cacheWarming is read from
# this file only. The first-boot seed (seed_home_skeleton.sh) runs it too, so a new
# workspace's first chat starts with these settings.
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
