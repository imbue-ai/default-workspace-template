"""Names shared by the sandbox's service, its sign-in program, its boot script, the image build and the connector that
mints it.

The paths, the port and the variable names here are a contract with two other parties: the web client, which drives a
sign-in through the service's routes, and the connector, which creates the sandbox with the ``AUTH_SANDBOX_*``
environment, probes the two health routes, and claims it for a user with the claim file.
"""

from pathlib import Path
from typing import Final

# Everything user-specific lives under this tmpfs, which dies with the sandbox and is never snapshotted.
RUNTIME_DIR: Final[Path] = Path("/run/auth-sandbox")
LATCHKEY_KEY_FILENAME: Final[str] = "latchkey_key"
SESSION_SETTINGS_FILENAME: Final[str] = "session_settings.json"
CONTROL_TOKEN_SHA256_FILENAME: Final[str] = "control_token_sha256"
SCREEN_TOKEN_SHA256_FILENAME: Final[str] = "screen_token_sha256"
SIGN_IN_REGISTRATION_FILENAME: Final[str] = "sign_in_registration.json"
SIGN_IN_OUTCOME_FILENAME: Final[str] = "sign_in_outcome.json"
# Where the stand-in for ``xdg-open`` leaves the address latchkey opens for a sign-in in the owner's own browser.
AUTHORIZATION_URL_FILENAME: Final[str] = "authorization_url"
LATCHKEY_DIRNAME: Final[str] = "latchkey"

# The connector writes the claim when it hands the sandbox to a user, which for a sandbox made on demand may be
# before the boot script has created RUNTIME_DIR, so it lives outside it, as the connect-info file does.
CLAIM_PATH: Final[Path] = Path("/run/auth-sandbox-claim.json")

# What the image build installs, outside the workspace tree so the sandbox's command is a fixed path.
INSTALL_DIR: Final[Path] = Path("/opt/auth-sandbox")
BOOT_SCRIPT_PATH: Final[Path] = INSTALL_DIR / "boot.sh"
SUPERVISORD_CONF_PATH: Final[Path] = INSTALL_DIR / "supervisord.conf"
# The template latchkey ``config.json``: minds' hidden built-ins and registered services, plus the browser entry
# naming the sign-in browser script. The boot script copies it into the sandbox's latchkey directory.
TEMPLATE_CONFIG_PATH: Final[Path] = INSTALL_DIR / "config.json"
# The browser latchkey launches for a sign-in: the Fortress launcher with its window at the display's corner.
SIGN_IN_BROWSER_PATH: Final[Path] = INSTALL_DIR / "sign-in-browser.sh"
# The stand-in for ``xdg-open``, in a directory of its own so that it can be put first on one program's ``PATH``:
# latchkey opens the address of a sign-in in the owner's own browser with ``xdg-open``, and a sandbox has no browser
# of the owner's to open it in.
SHIMS_DIR: Final[Path] = INSTALL_DIR / "shims"
XDG_OPEN_SHIM_NAME: Final[str] = "xdg-open"
# This library's own environment, synced from its own lock: no workspace venv carries it.
VENV_DIRNAME: Final[str] = "venv"
WORKSPACE_ROOT: Final[Path] = Path("/home/user/workspace")

# The Fortress launcher the Screen's env.d unit installs (system/scripts/env.d/2000-screen.sh); latchkey launches
# it through Playwright, by way of the sign-in browser script, as its configured browser.
FORTRESS_LAUNCHER_PATH: Final[Path] = Path("/opt/fortress/tilion-fortress/tilion")

# The Screen's display and audio, as system/apps/screen names them (``screen.primitives`` and
# ``screen.neko_config``); repeated here because the Screen is an app with its own tool environment, not a
# library this one can import.
SCREEN_DISPLAY: Final[str] = ":99"
SCREEN_RUNTIME_DIR: Final[str] = "/tmp/screen-runtime"
SCREEN_PULSE_SERVER: Final[str] = f"unix:{SCREEN_RUNTIME_DIR}/pulse.sock"
SCREEN_PORT: Final[int] = 8090
SCREEN_SERVICE_URL: Final[str] = f"http://127.0.0.1:{SCREEN_PORT}"
# The connect-info document the connector writes once it has read the sandbox's tunnels (the raw TCP one to
# neko's ICE mux) and the Screen reads on every connect-info request; outside RUNTIME_DIR, which is root-only.
CONNECT_INFO_PATH: Final[Path] = Path("/run/auth-sandbox-connect-info.json")

# The sandbox's own service, which the web client drives a sign-in through.
SERVICE_PORT: Final[int] = 8793
SERVICE_LOOPBACK_HOST: Final[str] = "127.0.0.1"
HEALTH_ROUTE: Final[str] = "/health"

# The non-secret environment the connector passes at sandbox create: the sign-in pins the browser's country (and,
# without a timezone from the session, its timezone) from the region, and the web client's origin is the one the
# service answers a browser's permission check for and the one that may frame the Screen.
SANDBOX_ID_ENV_VAR: Final[str] = "AUTH_SANDBOX_ID"
REGION_ENV_VAR: Final[str] = "AUTH_SANDBOX_REGION"
CHROME_ORIGIN_ENV_VAR: Final[str] = "AUTH_SANDBOX_CHROME_ORIGIN"
# What a sign-in in the owner's own browser hands latchkey to carry in the authorization request's ``state``, where
# the page the provider redirects to reads which web client the callback goes on to. The connector passes it when
# its tier has one, and a sandbox created with it offers such sign-ins.
CALLBACK_PAYLOAD_ENV_VAR: Final[str] = "AUTH_SANDBOX_CALLBACK_PAYLOAD"
# Names the file the stand-in for ``xdg-open`` writes its argument to; set for the sign-in program of a sign-in in
# the owner's own browser, and for nothing else.
AUTHORIZATION_URL_FILE_ENV_VAR: Final[str] = "AUTH_SANDBOX_AUTHORIZATION_URL_FILE"
# Which ``latchkey`` the sign-in runs; the npm global on PATH unless set.
LATCHKEY_BINARY_ENV_VAR: Final[str] = "AUTH_SANDBOX_LATCHKEY_BINARY"
DEFAULT_LATCHKEY_BINARY: Final[str] = "latchkey"

# The Fortress ``tilion`` launcher's environment: no activation prompt, the geo pinned so no network lookup sits
# on the sign-in's critical path, and one fingerprint seed per workspace so a service sees one device across that
# workspace's sign-ins.
TILION_NO_ACTIVATE_ENV_VAR: Final[str] = "TILION_NO_ACTIVATE"
TILION_TZ_ENV_VAR: Final[str] = "TILION_TZ"
TILION_COUNTRY_ENV_VAR: Final[str] = "TILION_COUNTRY"
TILION_SEED_ENV_VAR: Final[str] = "TILION_SEED"

LATCHKEY_DIRECTORY_ENV_VAR: Final[str] = "LATCHKEY_DIRECTORY"
LATCHKEY_GATEWAY_ENV_VAR: Final[str] = "LATCHKEY_GATEWAY"
LATCHKEY_DISABLE_COUNTING_ENV_VAR: Final[str] = "LATCHKEY_DISABLE_COUNTING"
DISPLAY_ENV_VAR: Final[str] = "DISPLAY"
XDG_RUNTIME_DIR_ENV_VAR: Final[str] = "XDG_RUNTIME_DIR"
PULSE_SERVER_ENV_VAR: Final[str] = "PULSE_SERVER"
PATH_ENV_VAR: Final[str] = "PATH"
