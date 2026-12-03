#!/bin/bash
# Installs xAI's Grok Build CLI (`grok`) at GROK_VERSION, checked against the
# per-arch sha256s below (xAI publishes none).
#
# GROK_VERSION is the version mngr's grok plugin is tested with. To bump, download
# https://x.ai/cli/grok-<version>-linux-{x86_64,aarch64}.gz and set GROK_VERSION
# and both sha256s from those files.
set -euo pipefail

GROK_VERSION="1.0.100"
: "${GROK_INSTALL_PATH:=/usr/local/bin/grok}"

# `grok --version` prints `grok <version> (<build>)`.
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
        sha256="0de65a827a8f81dee947136b859831464650d5aaf3c1a4cd2eb737d74ea44574"
        ;;
    aarch64 | arm64)
        asset_arch="aarch64"
        sha256="001fb7a2f5ecbccd8c566d1f53a9502cd64f3328130b3569d63b97a50d11c93e"
        ;;
    *) echo "install_grok: unsupported arch $arch" >&2; exit 1 ;;
esac

asset="grok-${GROK_VERSION}-linux-${asset_arch}.gz"
tmp="$(mktemp -d)"
staged=""
trap 'rm -rf "$tmp" ${staged:+"$staged"}' EXIT
# Beside the target, so it runs where /tmp is noexec and the rename is atomic.
staged="$(mktemp "${GROK_INSTALL_PATH}.XXXXXX")"

curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors -o "${tmp}/${asset}" "https://x.ai/cli/${asset}"
if ! echo "${sha256}  ${tmp}/${asset}" | sha256sum -c --status -; then
    echo "install_grok: ${asset} does not match its pinned sha256 ${sha256}" >&2
    exit 1
fi

gzip -dc "${tmp}/${asset}" > "$staged"
chmod 0755 "$staged"
if ! reports_pinned_version "$staged"; then
    echo "install_grok: the ${asset} binary does not report grok ${GROK_VERSION}" >&2
    exit 1
fi
mv -f "$staged" "$GROK_INSTALL_PATH"
