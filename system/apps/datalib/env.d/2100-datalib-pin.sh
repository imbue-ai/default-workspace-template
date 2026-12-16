#!/usr/bin/env bash
# env.d unit: bring a workspace that uses datalib to the release the datalib
# skill pins, without waiting for the skill's next use: at boot, and in an
# update-self apply, whose services restart and `env-converge upgrade` both
# run the units.
#
# A pin bump reaches a workspace as a change to the skill's install script, but
# the binaries under /home/user/.local/share/datalib and the Datalib app's
# datalib-http stay on the old release until that script runs again. This unit
# runs it when the script's record of the release the app runs (the `serving`
# file beside the releases) does not name the pin. The script does the rest: it
# downloads the release, waits while a sync is running, relinks, restarts the
# app, records the release and removes the old one.
#
# A workspace that never used datalib has no installed datalib program, and
# this unit does nothing there: datalib stays undownloaded until the skill is
# first used (system/apps/datalib/test_datalib_pin.py holds it to that).
#
# env.d contract: idempotent with a fast satisfied-check -- no markers.
set -euo pipefail

readonly REPO_ROOT="${ENV_CONVERGE_WORKSPACE_DIR:-/home/user/workspace}"
readonly INSTALL_SCRIPT="$REPO_ROOT/.agents/skills/datalib/scripts/install_datalib.sh"
readonly INSTALLED_PROGRAM="$REPO_ROOT/system/supervisord.conf.d/datalib.conf"
# The install script's own default: under the home that holds the workspace.
WORKSPACE_HOME="$(dirname "$REPO_ROOT")"
readonly WORKSPACE_HOME
readonly INSTALL_ROOT="${DATALIB_INSTALL_ROOT:-$WORKSPACE_HOME/.local/share/datalib}"

if [ ! -f "$INSTALLED_PROGRAM" ]; then
    echo "[env.d/datalib-pin] datalib is not used in this workspace, satisfied"
    exit 0
fi

pinned="$(sed -n 's/^readonly PINNED_VERSION="\(v[0-9.]*\)"$/\1/p' "$INSTALL_SCRIPT")"
if [ -z "$pinned" ]; then
    echo "[env.d/datalib-pin] $INSTALL_SCRIPT declares no PINNED_VERSION" >&2
    exit 1
fi
serving="$(cat "$INSTALL_ROOT/serving" 2>/dev/null || true)"
if [ "$serving" = "$pinned" ]; then
    echo "[env.d/datalib-pin] the Datalib app runs datalib $pinned, satisfied"
    exit 0
fi

echo "[env.d/datalib-pin] the Datalib app runs datalib ${serving:-of an unrecorded version}; moving to $pinned..."
bash "$INSTALL_SCRIPT"
