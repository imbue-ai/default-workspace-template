#!/usr/bin/env bash
# The one way setup_system.sh downloads anything (source it, then):
#
#   download <url> <dest>
#
# Every download goes to a third-party host (GitHub releases, nodejs.org,
# downloads.claude.ai), and each of them sometimes answers 5xx or 429 for a
# while, or resets a transfer midway. One such failure must not fail the whole
# provision -- least of all a live re-provision inside a running workspace,
# which has no build cache to fall back on. So curl retries every error with
# its exponential backoff (1 s, 2 s, 4 s, ...) and gives up once about two
# minutes have passed; that bound also caps a server's Retry-After. A download
# that still fails names its URL, which curl's own error line does not, and
# returns curl's exit status.

download() {
    local url="$1" dest="$2" status=0
    curl -fsSL --retry 10 --retry-all-errors --retry-max-time 120 -o "$dest" "$url" || status=$?
    if [ "$status" -ne 0 ]; then
        echo "download failed: $url" >&2
        return "$status"
    fi
}
