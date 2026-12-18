#!/usr/bin/env bash
# Installs the pi CLI at <version> in a directory of its own that is never written again, points
# the `pi` on PATH at it, and keeps the version `pi` ran before while removing older ones. A running
# pi loads parts of its package from disk long after it starts.
#
#   install_pi.sh <version> <dependency cutoff, npm's --before>
#
# npm's global tree holds a symlink to the current version, and <prefix>/bin/pi is npm's own link
# into it; while pi still runs from an `npm install -g` copy, that copy is kept and `pi` links past it.
set -euo pipefail

readonly PACKAGE="@earendil-works/pi-coding-agent"
readonly VERSION="$1"
readonly DEPENDENCY_CUTOFF="$2"
NPM_PREFIX="$(readlink -f "${PI_NPM_PREFIX:-$(npm prefix -g)}")"
readonly NPM_PREFIX
readonly VERSIONS_DIR="$NPM_PREFIX/lib/pi-coding-agent"
readonly VERSION_DIR="$VERSIONS_DIR/$VERSION"
readonly GLOBAL_PACKAGE="$NPM_PREFIX/lib/node_modules/$PACKAGE"
readonly PI_BIN="$NPM_PREFIX/bin/pi"

# Replaces <link> with a symlink to <target> in one rename.
switch_link() {
    local target="$1" link="$2"
    ln -sfn "$target" "$link.new"
    mv -Tf "$link.new" "$link"
}

running="$(readlink -f "$PI_BIN" || true)"
if [[ "$running" == "$VERSION_DIR/"* ]]; then
    exit 0
fi

if [ ! -d "$VERSION_DIR" ]; then
    staging="$VERSIONS_DIR/.$VERSION.partial"
    rm -rf "$staging"
    mkdir -p "$VERSIONS_DIR"
    npm install -g --prefix "$staging" --before "$DEPENDENCY_CUTOFF" "$PACKAGE@$VERSION"
    installed="$("$staging/bin/pi" --version)"
    if [ "$installed" != "$VERSION" ]; then
        echo "install_pi: npm installed pi $installed, not $VERSION" >&2
        exit 1
    fi
    mv -T "$staging" "$VERSION_DIR"
fi

previous=""
if [[ "$running" == "$VERSIONS_DIR/"* ]]; then
    previous="${running#"$VERSIONS_DIR/"}"
    previous="${previous%%/*}"
fi

if [ -d "$GLOBAL_PACKAGE" ] && [ ! -L "$GLOBAL_PACKAGE" ]; then
    if [[ "$running" == "$GLOBAL_PACKAGE/"* ]]; then
        switch_link "$VERSION_DIR/bin/pi" "$PI_BIN"
    else
        rm -rf "$GLOBAL_PACKAGE"
    fi
fi
if [ ! -d "$GLOBAL_PACKAGE" ] || [ -L "$GLOBAL_PACKAGE" ]; then
    mkdir -p "$(dirname "$GLOBAL_PACKAGE")" "$(dirname "$PI_BIN")"
    switch_link "$VERSION_DIR/lib/node_modules/$PACKAGE" "$GLOBAL_PACKAGE"
    switch_link "$(readlink "$VERSION_DIR/bin/pi")" "$PI_BIN"
fi

for dir in "$VERSIONS_DIR"/* "$VERSIONS_DIR"/.*.partial; do
    name="$(basename "$dir")"
    if [ -e "$dir" ] && [ "$name" != "$VERSION" ] && [ "$name" != "$previous" ]; then
        rm -rf "$dir"
    fi
done
