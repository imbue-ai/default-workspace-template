#!/usr/bin/env bash
# Installs the pi CLI in a directory of its own per version and dependency cutoff, and points `pi` on PATH at it.
#
#   install_pi.sh <version> <dependency cutoff, npm's --before>
set -euo pipefail

readonly PACKAGE="@earendil-works/pi-coding-agent"
readonly VERSION="$1"
readonly DEPENDENCY_CUTOFF="$2"
NPM_PREFIX="$(readlink -f "${PI_NPM_PREFIX:-$(npm prefix -g)}")"
readonly NPM_PREFIX
readonly VERSIONS_DIR="$NPM_PREFIX/lib/pi-coding-agent"
# Like `1.10.0+20261217T000000Z`.
readonly INSTALL_NAME="$VERSION+${DEPENDENCY_CUTOFF//[^0-9A-Za-z]/}"
readonly INSTALL_DIR="$VERSIONS_DIR/$INSTALL_NAME"
readonly GLOBAL_PACKAGE="$NPM_PREFIX/lib/node_modules/$PACKAGE"
readonly PI_BIN="$NPM_PREFIX/bin/pi"

# Replaces <link> with a symlink to <target> in one rename.
switch_link() {
    local target="$1" link="$2"
    ln -sfn "$target" "$link.new"
    mv -Tf "$link.new" "$link"
}

# The version the pi under <dir> reports, empty when it reports none.
installed_version() {
    "$1/bin/pi" --version 2>/dev/null || true
}

running="$(readlink -f "$PI_BIN" || true)"
is_installed=false
if [ "$(installed_version "$INSTALL_DIR")" = "$VERSION" ]; then
    is_installed=true
fi
if [ "$is_installed" = true ] && [[ "$running" == "$INSTALL_DIR/"* ]]; then
    exit 0
fi

if [ "$is_installed" = false ]; then
    staging="$VERSIONS_DIR/.$INSTALL_NAME.partial"
    rm -rf "$staging"
    mkdir -p "$VERSIONS_DIR"
    npm install -g --prefix "$staging" --before "$DEPENDENCY_CUTOFF" "$PACKAGE@$VERSION"
    installed="$("$staging/bin/pi" --version)"
    if [ "$installed" != "$VERSION" ]; then
        echo "install_pi: npm installed pi $installed, not $VERSION" >&2
        exit 1
    fi
    if [ -e "$INSTALL_DIR" ]; then
        replaced="$VERSIONS_DIR/.$INSTALL_NAME.replaced"
        rm -rf "$replaced"
        mv -T "$INSTALL_DIR" "$replaced"
    fi
    mv -T "$staging" "$INSTALL_DIR"
fi

previous=""
if [[ "$running" == "$VERSIONS_DIR/"* ]]; then
    previous="${running#"$VERSIONS_DIR/"}"
    previous="${previous%%/*}"
fi

if [ -d "$GLOBAL_PACKAGE" ] && [ ! -L "$GLOBAL_PACKAGE" ]; then
    if [[ "$running" == "$GLOBAL_PACKAGE/"* ]]; then
        switch_link "$INSTALL_DIR/bin/pi" "$PI_BIN"
    else
        rm -rf "$GLOBAL_PACKAGE"
    fi
fi
if [ ! -d "$GLOBAL_PACKAGE" ] || [ -L "$GLOBAL_PACKAGE" ]; then
    mkdir -p "$(dirname "$GLOBAL_PACKAGE")" "$(dirname "$PI_BIN")"
    switch_link "$INSTALL_DIR/lib/node_modules/$PACKAGE" "$GLOBAL_PACKAGE"
    switch_link "$(readlink "$INSTALL_DIR/bin/pi")" "$PI_BIN"
fi

for dir in "$VERSIONS_DIR"/* "$VERSIONS_DIR"/.*.partial "$VERSIONS_DIR"/.*.replaced; do
    name="$(basename "$dir")"
    if [ -e "$dir" ] && [ "$name" != "$INSTALL_NAME" ] && [ "$name" != "$previous" ]; then
        rm -rf "$dir"
    fi
done
