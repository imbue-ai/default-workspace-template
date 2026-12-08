#!/bin/bash
# Installs xAI's Grok Build CLI (`grok`) at GROK_VERSION, checked against the
# per-arch sha256s below.
#
# To bump, set GROK_VERSION to the version mngr's grok plugin is tested with,
# each sha256 to the unpacked binary's, as xAI publishes it at
# https://x.ai/cli/unified/agent-host-<version>-linux-<arch>.sha256, and
# agent_types.grok.version in .mngr/settings.toml to GROK_VERSION.
set -euo pipefail

GROK_VERSION="2.0.13"
: "${GROK_INSTALL_PATH:=/usr/local/bin/grok}"

# `grok --version` prints `grok <version> (<build>, public <version>) [unified]`.
reports_pinned_version() {
    case "$("$1" --version 2>/dev/null || true)" in
        "grok ${GROK_VERSION} ("*) return 0 ;;
        *) return 1 ;;
    esac
}

if [ -x "$GROK_INSTALL_PATH" ] && reports_pinned_version "$GROK_INSTALL_PATH"; then
    exit 0
fi

arch="$(uname -m)"
case "$arch" in
    x86_64 | amd64)
        asset_arch="x86_64"
        sha256="1f7bb5405f8f23ccaa306f0333b5f2320edbd36177f6954befb5236f6d59879d"
        ;;
    aarch64 | arm64)
        asset_arch="aarch64"
        sha256="e01466600da6f776a2bcf37e6b38eaa6e66cdbc11c15be4bdb91da1b0636533c"
        ;;
    *) echo "install_grok: unsupported arch $arch" >&2; exit 1 ;;
esac

asset="agent-host-${GROK_VERSION}-linux-${asset_arch}.gz"
tmp="$(mktemp -d)"
staged=""
trap 'rm -rf "$tmp" ${staged:+"$staged"}' EXIT
# Beside the target, so it runs where /tmp is noexec and the rename is atomic.
staged="$(mktemp "${GROK_INSTALL_PATH}.XXXXXX")"

curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors -o "${tmp}/${asset}" "https://x.ai/cli/unified/${asset}"
gzip -dc "${tmp}/${asset}" > "$staged"
if ! echo "${sha256}  ${staged}" | sha256sum -c --status -; then
    echo "install_grok: ${asset} does not unpack to its pinned sha256 ${sha256}" >&2
    exit 1
fi
chmod 0755 "$staged"
if ! reports_pinned_version "$staged"; then
    echo "install_grok: the ${asset} binary does not report grok ${GROK_VERSION}" >&2
    exit 1
fi
mv -f "$staged" "$GROK_INSTALL_PATH"
