#!/bin/bash
# Installs xAI's Grok Build CLI (`grok`) at GROK_VERSION, checked against the
# per-arch sha256s below.
#
# GROK_VERSION is the version mngr's grok plugin is tested with. Each sha256 is
# the unpacked binary's, as xAI publishes it at
# https://x.ai/cli/unified/agent-host-<version>-linux-<arch>.sha256. To bump, set
# GROK_VERSION and both sha256s from those files, and run the image-layer repro
# at the end of this file.
set -euo pipefail

GROK_VERSION="2.0.9"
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
        sha256="4a7e09e96ebdd84cb9ed132594a3f2221a3ab6c3408a9df75563cb1de1bfa993"
        ;;
    aarch64 | arm64)
        asset_arch="aarch64"
        sha256="d2bb3d5c083e2564348b230c56de72fad3c37d274dc6c778634d40ae3fda1d04"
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

# The runtime is left to grok's first start, in ~/.grok/runtime on the workspace volume: from an image layer, which keeps file times only to the second, grok fails to start with "Cross-device link (os error 18)".
# Image-layer repro, from the repo root; it passes when grok-check exits 0 and the count is 0 (grok reused the layer's runtime):
#   docker run --name grok-src -v "$PWD/system/scripts:/s:ro" debian:trixie-slim bash -c 'apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gzip && bash /s/install_grok.sh && grok local-admission unpack'
#   docker commit grok-src grok-committed
#   docker run --name grok-check grok-committed grok local-admission unpack
#   docker diff grok-check | grep -c '/runtime/[0-9a-f]'
#   docker rm grok-src grok-check && docker rmi grok-committed
# CLEANUP: once the image-layer repro passes for the pinned GROK_VERSION, unpack the runtime here into a GROK_AGENT_HOST_RUNTIME_DIR the image sets, and drop that variable from _GROK_VARIABLES in system/test_workspace_grok_config.py.
