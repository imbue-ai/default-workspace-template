#!/usr/bin/env bash
# Fetch the few non-Python files this workspace needs from mngr, from the source
# pyproject.toml gives it, into system/vendor/mngr-assets/ (gitignored).
#
# mngr itself is installed as Python packages from that same source; these are
# the files no published package carries:
#   apps/minds/imbue/minds/desktop_client/static/   the embed contract and the
#                                                   service icons the frontends
#                                                   bundle at build time
#   apps/minds/electron/link-externality-vectors.json
#                                                   the URLs the desktop app calls
#                                                   external, which workspace_ui's
#                                                   link classifier is tested against
#   style_guide.md                                  the base code style guide,
#                                                   docs/system/style_guide.md
#   skill_authoring_guide.md                        how to write a skill,
#                                                   docs/system/skill_authoring_guide.md
#   apps/minds/imbue/minds/desktop_client/workspace_profile_contract.json
#                                                   the workspace profile snapshot's
#                                                   format and keys, which
#                                                   workspace_profile is tested against
#   apps/minds/imbue/minds/workspace_programs/workspace_command_contract.json
#                                                   the commands Imbue Studio runs in
#                                                   this workspace, which
#                                                   system/test_studio_command_contract.py
#                                                   checks this template's scripts against
#
# A sparse, blob-filtered fetch pulls only those paths and the result carries a
# .commit marker naming the pin and the asset list, so re-running with both
# unchanged is a no-op.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ASSETS_DIR="$REPO_ROOT/system/vendor/mngr-assets"

# The pin may name the private mngr repo; the fetch below runs with the credential
# delivered to this build, if any (see _mngr_git_auth.sh). Run by hand, git's own
# credential helper applies as before.
. "$REPO_ROOT/system/scripts/_mngr_git_auth.sh"
ASSET_PATHS=(
    apps/minds/imbue/minds/desktop_client/static
    apps/minds/electron/link-externality-vectors.json
    style_guide.md
    skill_authoring_guide.md
    apps/minds/imbue/minds/desktop_client/workspace_profile_contract.json
    apps/minds/imbue/minds/workspace_programs/workspace_command_contract.json
)

read -r GIT_URL REV < <(python3 "$REPO_ROOT/system/scripts/workspace_bare_scripts/list_mngr_plugins.py" --pin --repo-root "$REPO_ROOT")
asset_list_hash="$(printf '%s\n' "${ASSET_PATHS[@]}" | shasum | cut -c1-12)"

marker="$REV $asset_list_hash"
if [ -f "$ASSETS_DIR/.commit" ] && [ "$(cat "$ASSETS_DIR/.commit")" = "$marker" ]; then
    exit 0
fi
source_tree="$(mktemp -d)"
trap 'rm -rf "$source_tree"' EXIT
git -C "$source_tree" init -q
git -C "$source_tree" remote add origin "$GIT_URL"
git -C "$source_tree" sparse-checkout set --no-cone "${ASSET_PATHS[@]}"
fetch_and_checkout() {
    mngr_git_auth_run git -C "$source_tree" fetch -q --depth=1 --filter=blob:none origin "$REV" &&
        # The blob filter leaves the asset files to be fetched lazily at checkout, which
        # needs the same credential the fetch did.
        mngr_git_auth_run git -C "$source_tree" checkout -q FETCH_HEAD
}

# With GitHub sync on, the global git config sends https://github.com/ through the
# latchkey gateway, which refuses every GitHub fetch once the workspace's GitHub
# connection has expired. A public pin needs no credential, so a failure that names
# the gateway is retried once without the global config.
if ! failure="$(fetch_and_checkout 2>&1)"; then
    gateway="$(git config --global --get-regexp '^url\..*\.insteadof$' |
        sed -n 's|^url\.\(.*\)/gateway/https://github\.com/\.insteadof https://github\.com/$|\1|p')" || true
    if [ -z "$gateway" ] || [[ "$failure" != *"$gateway"* ]]; then
        printf '%s\n' "$failure" >&2
        exit 1
    fi
    echo "note: the latchkey gateway refused the mngr asset fetch; retrying without it." >&2
    if ! GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 fetch_and_checkout; then
        echo "error: the mngr asset fetch failed without the latchkey gateway too. A GitHub connection that has expired or been revoked makes the gateway refuse every GitHub fetch: reconnect GitHub in the Permissions tab of this workspace's options in Imbue Studio." >&2
        exit 1
    fi
fi

staging="$ASSETS_DIR.tmp"
rm -rf "$staging"
mkdir -p "$staging"
for path in "${ASSET_PATHS[@]}"; do
    mkdir -p "$staging/$(dirname "$path")"
    cp -R "$source_tree/$path" "$staging/$path"
done
printf '%s\n' "$marker" > "$staging/.commit"
rm -rf "$ASSETS_DIR"
mv "$staging" "$ASSETS_DIR"
echo "fetched mngr assets at ${marker:0:10} into ${ASSETS_DIR#"$REPO_ROOT"/}"
