"""Where the served workspace lives: the system interface, the pinned mngr and its
uv tool, the workspace venv the Python apps run from, the npm workspace the frontend
bundles are built in, and the provisioner the apply re-runs.
"""

from __future__ import annotations

import re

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

# The chat app, whose process the apply pre-flights beside the shell.
CHAT_DIR = "system/apps/chat"

# The npm workspace every frontend belongs to -- one ``npm ci`` at its root, one lockfile.
# Which packages it holds, and which of them build a bundle, is read off the tree being
# applied (update_frontend_layout.py).
NPM_ROOT_DIR = "system"

NPM_ROOT_MANIFEST = f"{NPM_ROOT_DIR}/package.json"

NPM_LOCKFILE = f"{NPM_ROOT_DIR}/package-lock.json"

# The tooling every frontend shares; a change re-emits every bundle like a source change.
FRONTEND_TOOLING_PATHS = frozenset(
    {
        f"{NPM_ROOT_DIR}/eslint.config.js",
        f"{NPM_ROOT_DIR}/.prettierrc",
        f"{NPM_ROOT_DIR}/tsconfig.base.json",
    }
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

# The identity stamp each frontend build writes into its bundle: the git tree
# hashes, one per line, of the trees the app's `postbuild` names (its frontend
# directory, each workspace library it compiles in, and the npm lockfile) at the
# checkout's HEAD commit (best-effort, absent when the build ran with no git
# repo). It names the committed trees, not the working tree: uncommitted
# frontend edits at build time are not reflected in it, so a worker's bundle
# only describes its source when the worker built after committing. The apply
# reads the same `postbuild` from the merged tree and compares the stamp
# against that tree's hashes, so a populated bundle built from some other
# source -- a wrong --worker-tree, an old worker's leftovers -- falls back to a
# live build instead of being served as if it were the merged source. A live
# build in the merged checkout stamps that same hash, so for it the comparison
# is only a consistency check; the postbuild runs after any
# exit-0 build, and a build that wrote nothing is caught by the page check (no
# HTML document left; vite empties the output directory first), not by the stamp.
BUNDLE_STAMP_FILENAME = ".source-tree-hash"

# A stamping `postbuild`: `git rev-parse HEAD:<path>... > <static>/.source-tree-hash`, each path
# relative to the frontend directory; the stamp's directory is the bundle's. app_manifest's
# frontends.py reads the same shape; update-self cannot import it, since it runs from a staged
# copy with no dependencies.
STAMPING_POSTBUILD_PATTERN = re.compile(
    r"git rev-parse (?P<refs>(?:HEAD:\S+\s+)+)>\s*(?P<stamp>\S+/\.source-tree-hash)"
)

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
