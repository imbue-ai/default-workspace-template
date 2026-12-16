#!/usr/bin/env bash
# Format, or check, the tracked files the tidy formatter owns (config: tidy.json).
#
#   system/scripts/format_files.sh up [paths...]     # format in place
#   system/scripts/format_files.sh check [paths...]  # list unformatted files, exit 1 if any
#
# Paths default to the current directory. INCLUDE, EXCLUDE and FORMATTED_MARKDOWN
# below are the one definition of what is formatted: the pre-commit hook, CI and
# every npm package's format/format:check scripts run this script.
set -euo pipefail

if [ $# -lt 1 ] || { [ "$1" != "up" ] && [ "$1" != "check" ]; }; then
    echo "usage: $0 up|check [paths...]" >&2
    exit 2
fi
mode=$1
shift

INCLUDE='\.(js|jsx|mjs|cjs|ts|tsx|mts|cts|html|htm|css|scss|less|json|jsonc|json5|webmanifest|ya?ml|toml|md|graphql|ini|cfg)$|(^|/)(\.editorconfig|\.npmrc)$'
# Not formatted: tool-owned lockfiles; the workspace's own data/ and the agent
# harness config in .mngr/; vendored third-party code; recorded test data; API
# schemas and contracts that Python generates and tests compare byte for byte;
# payloads captured from Claude Code; and minified assets.
EXCLUDE='(^|/)(pnpm-lock\.yaml|package-lock\.json)$'
EXCLUDE+='|^data/|^\.mngr/'
EXCLUDE+='|(^|/)vendor/'
EXCLUDE+='|^system/libs/workspace_ui/src/guacamole_keyboard\.js$'
EXCLUDE+='|/(testdata|fixtures|test_fixtures)/'
EXCLUDE+='|^system/apps/system_interface/workspace_routes_api\.json$'
EXCLUDE+='|^system/apps/system_interface/workspace_routes_api_frozen/'
EXCLUDE+='|^system/libs/workspace_initial_data/src/workspace_initial_data/workspace_initial_data_contract\.json$'
EXCLUDE+='|^system/apps/chat/imbue/chat/harnesses/claude/(baked_model_catalog|statusline_payload)_v[0-9_]+\.json$'
EXCLUDE+='|\.min\.[a-z]+$'
# Markdown is formatted only in the design documents. Everything else in
# Markdown here is read by a workspace's agents, whose tables tidy would pad
# with whitespace they pay for, or is rewritten by its own tooling.
FORMATTED_MARKDOWN='^docs/(specs|design|system/blueprint|system/specs)/'

top=$(git rev-parse --show-toplevel)
files=()
while IFS= read -r path; do
    if [[ "$path" == *.md ]] && ! [[ "$path" =~ $FORMATTED_MARKDOWN ]]; then
        continue
    fi
    if [ -f "$top/$path" ] && [ ! -L "$top/$path" ]; then
        files+=("$path")
    fi
done < <(git --literal-pathspecs ls-files --full-name -- "${@:-.}" | grep -E "$INCLUDE" | grep -v -E "$EXCLUDE" || true)

if [ ${#files[@]} -eq 0 ]; then
    exit 0
fi
cd "$top"
exec "$top/system/scripts/tidy.sh" "$mode" "${files[@]}"
