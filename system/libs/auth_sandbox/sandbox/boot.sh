#!/bin/bash
# The sandbox's command: lay out a blank sandbox from the environment the connector passes at create, start the claim
# watcher and supervisord, start the Screen's stack, and end the sandbox when the claim ends.
#
# The connector passes nothing about a user at create (a pooled sandbox has none yet): the sandbox's own id, its
# region (read later by the sign-in), the web client's origin and, where its tier has one, the callback payload of
# a sign-in in the owner's own browser (read by the service and the sign-in). The service starts with no control
# token digest and the Screen gated with no owner token digest, so neither admits anyone from outside, and their
# health routes are what the connector's readiness checks read. When the connector claims the sandbox for a user it
# writes /run/auth-sandbox-claim.json, which auth-sandbox-await-claim installs as the two digest files; the watcher
# returns at the claim's end, and this script then stops supervisord and exits, which ends the Modal sandbox.
#
# Installed at /opt/auth-sandbox/boot.sh by auth_sandbox.modal_image_build; its source is
# system/libs/auth_sandbox/sandbox/boot.sh.
set -euo pipefail

readonly REPO_ROOT="/home/user/workspace"
readonly INSTALL_DIR="/opt/auth-sandbox"
readonly RUNTIME_DIR="/run/auth-sandbox"
readonly SCREEN_URL="http://127.0.0.1:8090"
readonly CLAIM_WATCHER="$INSTALL_DIR/venv/bin/auth-sandbox-await-claim"
# The connector writes this after it reads the sandbox's tunnels, before or after this script runs, so
# the script leaves it alone; the Screen reads it on every connect-info request.
readonly CONNECT_INFO_PATH="/run/auth-sandbox-connect-info.json"
# How long the Screen service gets to answer its health route before the boot gives up on starting
# the stack early (a viewer's first page load starts it too, so this is a head start, not a gate).
readonly SCREEN_READY_TIMEOUT_SECONDS=120

: "${AUTH_SANDBOX_CHROME_ORIGIN:?AUTH_SANDBOX_CHROME_ORIGIN must carry the web client origin}"
# It lands in headers, so a stray line break or separator would add a policy directive the connector never sent.
if [[ ! "$AUTH_SANDBOX_CHROME_ORIGIN" =~ ^https?://[A-Za-z0-9.-]+(:[0-9]+)?$ ]]; then
    echo "auth-sandbox boot: AUTH_SANDBOX_CHROME_ORIGIN must be a bare origin, with no path or trailing slash" >&2
    exit 1
fi

# The image moved root's home to /home/user; pin it so the XFCE session and the sign-in agree whatever the
# sandbox runtime set.
export HOME="/home/user"
export PATH="/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Everything user-specific lives under the tmpfs runtime dir, never on the snapshotted filesystem.
umask 077
mkdir -p "$RUNTIME_DIR/latchkey"
cp "$INSTALL_DIR/config.json" "$RUNTIME_DIR/latchkey/config.json"
# The latchkey plugins the image carries (Spotify, Garmin Connect, Strava). Latchkey loads whatever is under its
# directory's plugins/ and a sign-in only reads them, so the image's copy is linked in rather than copied.
ln -sfn "$INSTALL_DIR/plugins" "$RUNTIME_DIR/latchkey/plugins"
umask 022

export LATCHKEY_DIRECTORY="$RUNTIME_DIR/latchkey"
export LATCHKEY_DISABLE_COUNTING=1
# The sandbox has no gateway; a value inherited from the image would send local latchkey runs to it.
unset LATCHKEY_GATEWAY LATCHKEY_GATEWAY_PASSWORD LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE

# What the Screen reads at start (supervisord's programs inherit its environment). The sandbox's service reads
# AUTH_SANDBOX_CHROME_ORIGIN itself, and supervisord.conf names the address it serves on.
export SCREEN_LISTEN_HOST="0.0.0.0"
export SCREEN_OWNER_TOKEN_SHA256_FILE="$RUNTIME_DIR/screen_token_sha256"
export SCREEN_FRAME_ANCESTORS="$AUTH_SANDBOX_CHROME_ORIGIN"
export SCREEN_CONNECT_INFO_PATH="$CONNECT_INFO_PATH"
# VP8, which every browser decodes over WebRTC (Firefox decodes H.264 only with Cisco's OpenH264
# plugin), whatever browser the user signs in from.
export SCREEN_VIDEO_CODEC="vp8"
# VP8 at twice the profile's bitrate with a deeper rate-control buffer and a finer quantizer floor: a sign-in is
# mostly text, which stays sharp while a page scrolls and right after it changes.
export SCREEN_VIDEO_QUALITY="high"
# One display size, whatever the viewer's frame, and exactly latchkey's login window: Playwright's 1280x720
# viewport in a 1288x805 window, which sign-in-browser.sh places at the top left corner, plus one row
# for an even height (VP8 encodes I420). A display a small viewer shrank would cut the window off, and a
# larger one spends the viewer's screen on empty desktop; the viewer scales the picture to its frame.
export SCREEN_FIXED_SIZE="1288x806"
# The control profile (30 fps, 8000 kbit/s at high quality) from the first frame: the sandbox exists for one user actively
# signing in, so the picture never drops to the idle or watch profile while nobody holds control or types.
export SCREEN_VIDEO_PROFILE="control"
# A desktop session without the XFCE panel: the user signs in through one browser window, and a panel
# would offer only what the sandbox does not have.
export SCREEN_DESKTOP_PANEL="off"
# neko as an ICE lite agent: the one candidate it is reached on is the Modal TCP tunnel, so it answers
# the viewer's checks and gathers nothing of its own.
export SCREEN_ICE_LITE="on"

# xfwm4 without its compositor. Under a compositing manager Chromium draws its restored window's shadow
# inside its own X window (16 px left and right, 10 px above, 32 px below), so the 1288x805 window Playwright
# sizes would show a 1256x763 browser framed in black, its page cut 24 px short on the right and 44 px at the
# bottom; without one the whole X window is the browser. xfwm4 reads its channel when the Screen's stack starts
# it, and xfconfd fills in every property this file leaves out.
mkdir -p "$HOME/.config/xfce4/xfconf/xfce-perchannel-xml"
cat > "$HOME/.config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml" <<'EOF'
<?xml version="1.1" encoding="UTF-8"?>

<channel name="xfwm4" version="1.0">
  <property name="general" type="empty">
    <property name="use_compositing" type="bool" value="false"/>
  </property>
</channel>
EOF

mkdir -p /var/log/supervisor "$REPO_ROOT/data/.state"
cd "$REPO_ROOT"

# Started ahead of everything else: the connector claims a sandbox made on demand as soon as it creates it,
# and the web client sends its first request once the service and the Screen answer.
"$CLAIM_WATCHER" &
CLAIM_WATCHER_PID=$!
supervisord -n -c "$INSTALL_DIR/supervisord.conf" &
SUPERVISORD_PID=$!
IS_SIGNALLED=0
trap 'IS_SIGNALLED=1; kill -TERM "$CLAIM_WATCHER_PID" "$SUPERVISORD_PID" 2>/dev/null || true' TERM INT

# Start the Screen's stack (Xorg, XFCE, PulseAudio, neko) before any viewer arrives. The bound is on
# the clock, not on the number of probes: each one may wait on its own timeout.
SECONDS=0
while ((SECONDS < SCREEN_READY_TIMEOUT_SECONDS)); do
    if curl -fsS --max-time 2 "$SCREEN_URL/health" >/dev/null 2>&1; then
        break
    fi
    if ! kill -0 "$SUPERVISORD_PID" 2>/dev/null; then
        echo "auth-sandbox boot: supervisord exited before the Screen service answered" >&2
        kill -TERM "$CLAIM_WATCHER_PID" 2>/dev/null || true
        exit 1
    fi
    sleep 1
done
if curl -fsS --max-time 60 -X POST "$SCREEN_URL/api/start" >/dev/null; then
    echo "auth-sandbox boot: the Screen's stack is starting"
else
    echo "auth-sandbox boot: the Screen's stack did not start early; a viewer's first load starts it" >&2
fi

# The watcher returns at the claim's end (or fails); supervisord returns only if it dies. Either one
# ending ends the sandbox, as does a signal (the trap above stops both, which ends this wait).
EXIT_STATUS=0
wait -n "$CLAIM_WATCHER_PID" "$SUPERVISORD_PID" || EXIT_STATUS=$?
if ((IS_SIGNALLED)); then
    echo "auth-sandbox boot: stopped by a signal; ending the sandbox" >&2
elif ! kill -0 "$SUPERVISORD_PID" 2>/dev/null; then
    echo "auth-sandbox boot: supervisord exited; ending the sandbox" >&2
    EXIT_STATUS=1
elif ((EXIT_STATUS == 0)); then
    echo "auth-sandbox boot: the claim ended; ending the sandbox"
else
    echo "auth-sandbox boot: the claim watcher exited $EXIT_STATUS; ending the sandbox" >&2
fi
kill -TERM "$CLAIM_WATCHER_PID" "$SUPERVISORD_PID" 2>/dev/null || true
# A trapped signal interrupts a wait while supervisord is still stopping its children; the second wait
# lets it drain, so this script exits with supervisord rather than ahead of it.
wait "$SUPERVISORD_PID" 2>/dev/null || true
wait "$SUPERVISORD_PID" 2>/dev/null || true
exit "$EXIT_STATUS"
