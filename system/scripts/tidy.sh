#!/usr/bin/env bash
# Run the pinned tidy formatter (https://tidy.lukeed.com), downloading it on first use.
#
#   system/scripts/tidy.sh up <paths>...     # format in place
#   system/scripts/tidy.sh check <paths>...  # list unformatted files, exit 1 if any
#
# The binary is cached per version under ${XDG_CACHE_HOME:-~/.cache}/imbue-tidy and
# verified against the checksums below. It is invoked by absolute path because macOS
# ships an unrelated `tidy` (HTML Tidy) in /usr/bin.
#
# To bump: change TIDY_VERSION and copy each platform's checksum from the release's
# `<archive>.sha256` asset on https://github.com/lukeed/tidy/releases.
set -euo pipefail

TIDY_VERSION="v2.2.1"

case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)
        target="x86_64-unknown-linux-musl"
        sha256="88dc0c236a5b414b51b667d5953b8299aa2ac7fbb6e8f5eb5b15b259a1129ad9"
        ;;
    Linux-aarch64 | Linux-arm64)
        target="aarch64-unknown-linux-musl"
        sha256="e0f0750bcc452b31392ef15538fe1b77c3d873f2afdfe900a2681c62e6332c00"
        ;;
    Darwin-x86_64)
        target="x86_64-apple-darwin"
        sha256="425730c99c660f60049cc06a07be89a01a0570712278a1b89cc94232cb4309a3"
        ;;
    Darwin-arm64)
        target="aarch64-apple-darwin"
        sha256="534729c2fa78c514416a29932b39cff34f1aaf6d5f09d301870c0d22f7d0535c"
        ;;
    *)
        echo "system/scripts/tidy.sh: no tidy build for $(uname -s)-$(uname -m)" >&2
        exit 2
        ;;
esac

install_dir="${XDG_CACHE_HOME:-$HOME/.cache}/imbue-tidy/$TIDY_VERSION"
binary="$install_dir/tidy"

if [ ! -x "$binary" ]; then
    mkdir -p "$install_dir"
    staging=$(mktemp -d "$install_dir/.download.XXXXXX")
    trap 'rm -rf "$staging"' EXIT
    archive="tidy-$target.tar.gz"
    curl -fsSL --retry 3 -o "$staging/$archive" \
        "https://github.com/lukeed/tidy/releases/download/$TIDY_VERSION/$archive"
    if command -v sha256sum >/dev/null; then
        actual=$(sha256sum "$staging/$archive" | cut -d' ' -f1)
    else
        actual=$(shasum -a 256 "$staging/$archive" | cut -d' ' -f1)
    fi
    if [ "$actual" != "$sha256" ]; then
        echo "system/scripts/tidy.sh: checksum mismatch for $archive (expected $sha256, got $actual)" >&2
        exit 2
    fi
    tar -xzf "$staging/$archive" -C "$staging" tidy
    # Rename into place so a concurrent run never sees a partial binary.
    mv -f "$staging/tidy" "$binary"
    # exec skips the EXIT trap, so clean up here.
    rm -rf "$staging"
    trap - EXIT
fi

exec "$binary" "$@"
