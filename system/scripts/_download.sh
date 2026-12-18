#!/usr/bin/env bash
# The one way setup_system.sh downloads anything (source it, then):
#
#   download <url> <dest>
#
# The hosts it downloads from sometimes answer 5xx or 429 for a while, or reset
# a transfer midway, and one such failure must not fail a provision. So curl
# retries every error with its exponential backoff (1 s, 2 s, 4 s, ...) and
# gives up once about two minutes have passed, a bound that also caps a
# server's Retry-After. A download that still fails names its URL, which curl's
# own error line does not, and returns curl's exit status.

# Strict mode. setup_system.sh already sets it, so this is a no-op there and
# keeps the library safe to source from anywhere.
set -euo pipefail

download() {
    local url="$1" dest="$2" status=0
    curl -fsSL --retry 10 --retry-all-errors --retry-max-time 120 -o "$dest" "$url" || status=$?
    if [ "$status" -ne 0 ]; then
        echo "download failed: $url" >&2
        return "$status"
    fi
}
