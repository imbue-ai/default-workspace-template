#!/usr/bin/env bash
# Install Claude Code <version> (setup_system.sh passes its CLAUDE_CODE_VERSION):
#
#   install_claude_code.sh <version>
#
# It downloads only that release, through `download` (see _download.sh), checks
# it against the sha256 the release's manifest lists, and has the binary install
# itself: `claude install` sets up ~/.local/bin/claude, and downloads nothing
# more when the version is already installed. claude.ai/install.sh would first
# download the newest release, ~400 MB, with no retry.
set -euo pipefail

version="$1"
. "$(dirname "$0")/_download.sh"

case "$(uname -m)" in
    x86_64) platform="linux-x64" ;;
    aarch64) platform="linux-arm64" ;;
    *) echo "Unsupported architecture for Claude Code: $(uname -m)" >&2; exit 1 ;;
esac
release="https://downloads.claude.ai/claude-code-releases/${version}"

# On disk, not under /tmp: a running workspace mounts /tmp as a RAM-backed tmpfs.
staging_dir="$(mktemp -d /var/tmp/claude-code.XXXXXX)"
trap 'rm -rf "$staging_dir"' EXIT
download "${release}/manifest.json" "${staging_dir}/manifest.json"
sha256="$(jq -r --arg platform "$platform" '.platforms[$platform].checksum' "${staging_dir}/manifest.json")"
download "${release}/${platform}/claude" "${staging_dir}/claude"
echo "${sha256}  ${staging_dir}/claude" | sha256sum -c -
chmod 0755 "${staging_dir}/claude"
(cd "$staging_dir" && ./claude install "$version")
