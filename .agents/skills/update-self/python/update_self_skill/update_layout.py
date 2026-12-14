"""Where the served workspace lives: the system interface, the pinned mngr and its
uv tool, the workspace venv the Python apps run from, the frontend bundle, and the
provisioner the apply re-runs.
"""

from __future__ import annotations

from typing import NamedTuple

# The pinned-toolchain provisioner: the one script every provider runs to
# install the global toolchain (system packages, language runtimes, pinned
# CLIs). Its effects land at image-build / workspace-create time rather than at
# runtime, so a change to it -- or to any installer it chains -- never reaches
# a *live* workspace by restarting a service: the apply re-runs it live
# (idempotent) for the files it reads (:func:`read_provisioner_inputs`).
PROVISIONER_SCRIPT = "system/scripts/setup_system.sh"

# The supervisord program table: the daemon's config and the per-program drop-ins its
# ``[include]`` glob pulls in. A rollback re-reads it when the update changed either.
SUPERVISORD_CONF = "system/supervisord.conf"
SUPERVISORD_DROPIN_DIR = "system/supervisord.conf.d/"


# The served app and the build surfaces. These mirror
# system/scripts/build_workspace.sh -- the source of truth for how the served
# environment is constructed.
SYSTEM_INTERFACE_DIR = "system/apps/system_interface"

FRONTEND_DIR = f"{SYSTEM_INTERFACE_DIR}/frontend"

# The chat app: the workspace's second frontend, built beside the shell's.
CHAT_DIR = "system/apps/chat"

CHAT_FRONTEND_DIR = f"{CHAT_DIR}/frontend"

# The Getting Started app: the third frontend, built beside the other two.
GETTING_STARTED_DIR = "system/apps/getting_started"

GETTING_STARTED_FRONTEND_DIR = f"{GETTING_STARTED_DIR}/frontend"

# The Files app, whose bundle its own server serves.
FILES_DIR = "system/apps/files"

FILES_FRONTEND_DIR = f"{FILES_DIR}/frontend"

# The Routines app, whose bundle its own server serves from inside its package.
ROUTINES_DIR = "system/apps/routines"

ROUTINES_FRONTEND_DIR = f"{ROUTINES_DIR}/frontend"

# The Screen, whose viewer its own server serves from inside its package.
SCREEN_DIR = "system/apps/screen"

SCREEN_FRONTEND_DIR = f"{SCREEN_DIR}/frontend"

# The Style Guide app, whose bundle its own server serves from inside its package.
STYLE_GUIDE_DIR = "system/apps/style_guide"

STYLE_GUIDE_FRONTEND_DIR = f"{STYLE_GUIDE_DIR}/frontend"

# The Onboarding checklist app, whose bundle its own server serves from inside its package.
ONBOARDING_CHECKLIST_DIR = "system/apps/onboarding_checklist"

ONBOARDING_CHECKLIST_FRONTEND_DIR = f"{ONBOARDING_CHECKLIST_DIR}/frontend"

# The System Monitor app, whose bundle its own server serves from inside its package.
SYSTEM_MONITOR_DIR = "system/apps/system_monitor"

SYSTEM_MONITOR_FRONTEND_DIR = f"{SYSTEM_MONITOR_DIR}/frontend"

# The frontends' shared library (source only: each app's build compiles what it imports) and
# the npm workspace every frontend belongs to -- one ``npm ci`` at its root, one lockfile.
FRONTEND_LIB_DIR = "system/libs/workspace_ui"

NPM_ROOT_DIR = "system"

NPM_LOCKFILE = f"{NPM_ROOT_DIR}/package-lock.json"

# The manifests whose change means the frontends' dependencies moved (an ``npm ci``).
NPM_MANIFEST_PATHS = frozenset(
    {
        f"{NPM_ROOT_DIR}/package.json",
        NPM_LOCKFILE,
        f"{FRONTEND_DIR}/package.json",
        f"{CHAT_FRONTEND_DIR}/package.json",
        f"{GETTING_STARTED_FRONTEND_DIR}/package.json",
        f"{FILES_FRONTEND_DIR}/package.json",
        f"{ROUTINES_FRONTEND_DIR}/package.json",
        f"{SCREEN_FRONTEND_DIR}/package.json",
        f"{STYLE_GUIDE_FRONTEND_DIR}/package.json",
        f"{ONBOARDING_CHECKLIST_FRONTEND_DIR}/package.json",
        f"{SYSTEM_MONITOR_FRONTEND_DIR}/package.json",
        f"{FRONTEND_LIB_DIR}/package.json",
    }
)

# The tooling every frontend shares; a change re-emits every bundle like a source change.
FRONTEND_TOOLING_PATHS = frozenset(
    {
        f"{NPM_ROOT_DIR}/eslint.config.js",
        f"{NPM_ROOT_DIR}/.prettierrc",
        f"{NPM_ROOT_DIR}/tsconfig.base.json",
    }
)

# Every directory whose change re-emits a bundle: each frontend and the library they share.
FRONTEND_SOURCE_DIRS = (
    FRONTEND_DIR,
    CHAT_FRONTEND_DIR,
    GETTING_STARTED_FRONTEND_DIR,
    FILES_FRONTEND_DIR,
    ROUTINES_FRONTEND_DIR,
    SCREEN_FRONTEND_DIR,
    STYLE_GUIDE_FRONTEND_DIR,
    ONBOARDING_CHECKLIST_FRONTEND_DIR,
    SYSTEM_MONITOR_FRONTEND_DIR,
    FRONTEND_LIB_DIR,
)

# mngr is installed from the public repo at the commit pyproject.toml pins in
# [tool.uv.sources].
PYPROJECT_PATH = "pyproject.toml"

# Fetches the files the pinned mngr commit carries that no package does, into the
# gitignored system/vendor/mngr-assets the frontends and docs/system/style_guide.md read.
MNGR_ASSETS_SCRIPT = "system/scripts/fetch_mngr_assets.sh"

# Where that script writes, and the staging directory it swaps in from.
MNGR_ASSETS_DIR = "system/vendor/mngr-assets"
MNGR_ASSETS_STAGING_DIR = f"{MNGR_ASSETS_DIR}.tmp"

MNGR_TOOL_NAME = "imbue-mngr"

MNGR_EXECUTABLE = "mngr"

# Every Python app's console scripts, as ``uv sync --all-packages`` installs them into the
# workspace venv. Each app's supervisord program execs its entry point from here, which is
# the app's only install, so the pre-flight boots these paths too.
VENV_BIN_DIR = ".venv/bin"

SYSTEM_INTERFACE_EXECUTABLE = f"{VENV_BIN_DIR}/system-interface"
# The chat app's console script (``[project.scripts]`` of system/apps/chat), the process that
# imports mngr and the harness plugins; the apply pre-flights it beside the shell.
CHAT_EXECUTABLE = f"{VENV_BIN_DIR}/chat-app"

# uv records how a tool was installed here, inside the tool's own directory.
RECEIPT = "uv-receipt.toml"

# The plugin set the mngr tool is built with, as install_mngr.py reads it. The
# receipt only knows the plugins it was installed with *last time*, so a release
# that ships a new plugin needs this to reach an existing workspace: the merged
# tree's manifest is unioned into the reinstall, keyed by the name the plugin
# table uses for the tool.
PLUGIN_MANIFEST_PATH = "system/config/mngr_plugins.toml"

MNGR_PLUGIN_KEY = "mngr"

# Every ``system/apps/<package>/`` with an ``app.toml`` manifest is an app; the
# manifest names it and says whether it is critical (held to its health in the
# apply). A built-in Python app under it is a member of the root uv workspace and
# runs from the workspace venv; any other package there is a user package, a
# standalone project with its own lock and venv (user_packages.py).
APPS_DIR = "system/apps"

MANIFEST_FILENAME = "app.toml"

# The frontend build output the backend serves at ``/``. Both ``node_modules``
# and this ``static/`` bundle are gitignored, so they never appear in a diff --
# they are protected by the pre-apply snapshots instead.
STATIC_DIR = f"{SYSTEM_INTERFACE_DIR}/imbue/system_interface/static"

FRONTEND_BUILD_INDEX = f"{STATIC_DIR}/index.html"

CHAT_STATIC_DIR = f"{CHAT_DIR}/imbue/chat/static"

CHAT_FRONTEND_BUILD_INDEX = f"{CHAT_STATIC_DIR}/chat.html"

GETTING_STARTED_STATIC_DIR = f"{GETTING_STARTED_DIR}/src/getting_started/static"
GETTING_STARTED_FRONTEND_BUILD_INDEX = f"{GETTING_STARTED_STATIC_DIR}/index.html"

FILES_STATIC_DIR = f"{FILES_DIR}/static"
FILES_FRONTEND_BUILD_INDEX = f"{FILES_STATIC_DIR}/index.html"

ROUTINES_STATIC_DIR = f"{ROUTINES_DIR}/src/routines_app/static"
ROUTINES_FRONTEND_BUILD_INDEX = f"{ROUTINES_STATIC_DIR}/index.html"

SCREEN_STATIC_DIR = f"{SCREEN_DIR}/src/screen/static"
SCREEN_FRONTEND_BUILD_INDEX = f"{SCREEN_STATIC_DIR}/index.html"
STYLE_GUIDE_STATIC_DIR = f"{STYLE_GUIDE_DIR}/src/style_guide_app/static"
STYLE_GUIDE_FRONTEND_BUILD_INDEX = f"{STYLE_GUIDE_STATIC_DIR}/index.html"
ONBOARDING_CHECKLIST_STATIC_DIR = (
    f"{ONBOARDING_CHECKLIST_DIR}/src/onboarding_checklist/static"
)
ONBOARDING_CHECKLIST_FRONTEND_BUILD_INDEX = (
    f"{ONBOARDING_CHECKLIST_STATIC_DIR}/index.html"
)

SYSTEM_MONITOR_STATIC_DIR = f"{SYSTEM_MONITOR_DIR}/src/system_monitor/static"
SYSTEM_MONITOR_FRONTEND_BUILD_INDEX = f"{SYSTEM_MONITOR_STATIC_DIR}/index.html"


class FrontendBundle(NamedTuple):
    """One frontend's build: the app it belongs to, its sources, and the bundle its backend serves.

    ``snapshot_name`` names its pre-apply copy; ``index_path`` is the document whose presence
    says the build wrote a bundle at all.
    """

    app: str
    snapshot_name: str
    frontend_dir: str
    static_dir: str
    index_path: str


# Every bundle the apply builds, installs, snapshots and verifies. One ``npm run build`` at
# the npm root emits them all.
FRONTEND_BUNDLES = (
    FrontendBundle(
        "system_interface", "bundle", FRONTEND_DIR, STATIC_DIR, FRONTEND_BUILD_INDEX
    ),
    FrontendBundle(
        "chat",
        "chat_bundle",
        CHAT_FRONTEND_DIR,
        CHAT_STATIC_DIR,
        CHAT_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "getting_started",
        "getting_started_bundle",
        GETTING_STARTED_FRONTEND_DIR,
        GETTING_STARTED_STATIC_DIR,
        GETTING_STARTED_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "files",
        "files_bundle",
        FILES_FRONTEND_DIR,
        FILES_STATIC_DIR,
        FILES_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "routines",
        "routines_bundle",
        ROUTINES_FRONTEND_DIR,
        ROUTINES_STATIC_DIR,
        ROUTINES_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "screen",
        "screen_bundle",
        SCREEN_FRONTEND_DIR,
        SCREEN_STATIC_DIR,
        SCREEN_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "style_guide",
        "style_guide_bundle",
        STYLE_GUIDE_FRONTEND_DIR,
        STYLE_GUIDE_STATIC_DIR,
        STYLE_GUIDE_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "onboarding_checklist",
        "onboarding_checklist_bundle",
        ONBOARDING_CHECKLIST_FRONTEND_DIR,
        ONBOARDING_CHECKLIST_STATIC_DIR,
        ONBOARDING_CHECKLIST_FRONTEND_BUILD_INDEX,
    ),
    FrontendBundle(
        "system_monitor",
        "system_monitor_bundle",
        SYSTEM_MONITOR_FRONTEND_DIR,
        SYSTEM_MONITOR_STATIC_DIR,
        SYSTEM_MONITOR_FRONTEND_BUILD_INDEX,
    ),
)

# The identity stamp each frontend build writes into its bundle: the git tree
# hashes, one per line, of the app's frontend directory, the shared library
# and the npm lockfile at the checkout's HEAD commit (an npm `postbuild` step
# in the app's package.json running `git rev-parse` on the three; best-effort,
# absent when the build ran with no git repo). It names the committed trees,
# not the working tree: uncommitted frontend edits at build time are not
# reflected in it, so a worker's bundle only describes its source when the
# worker built after committing. The apply compares it against the merged
# tree's own hashes, so a populated bundle built from some other source -- a
# wrong --worker-bundle path, an old worker's leftovers -- falls back to a
# live build instead of being served as if it were the merged source. A live
# build in the merged checkout stamps that same hash, so for it the comparison
# is only a consistency check; the postbuild runs after any
# exit-0 build, and a build that wrote nothing is caught by the index check
# (vite empties the output directory first), not by the stamp.
BUNDLE_STAMP_FILENAME = ".source-tree-hash"

# The environment the provisioner runs under when re-run live: the image
# build's, not the calling agent's. Root's passwd home moves to /home/user at
# runtime, so an agent-driven run carries HOME=/home/user, and an installer
# that follows $HOME then lands beside neither the checks nor the PATH entries
# the script fixes to /root/.local (this is what a Claude pin bump hit). Only
# the two values that diverge are pinned; everything else ambient (proxies,
# apt configuration) is kept.
PROVISIONER_HOME = "/root"

PROVISIONER_PATH = (
    "/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)

DEFAULT_WORKSPACE_URL = "http://127.0.0.1:8000"

# The app registry the shell reads and every app registers into (contracts section 3).
APPS_REGISTRY_PATH = "data/.state/apps.toml"

# The registration script every supervised app's program line runs; ``--remove`` drops a row.
# own-process: other-tree -- update-self's staged copy runs the workspace tree's registration script
FORWARD_PORT_SCRIPT = "system/scripts/forward_port.py"

ENV_WORKSPACE_URL = "MINDS_WORKSPACE_SERVER_URL"
