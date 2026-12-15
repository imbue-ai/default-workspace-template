# Pinned by index digest, not by tag: every apt operation in the image resolves
# against the frozen archive at .mngr/apt-snapshot-timestamp, and apt refuses to
# downgrade, so the base's own package versions must exist in that snapshot (a
# floating tag can move to a newer Debian point release than the snapshot). Bump
# this digest together with the snapshot timestamp, never alone; the release
# runbook in the mngr monorepo (apps/minds/docs/deploy/ops/app-release.md, step
# 0) and its release test check that the pair still agrees. Resolve a tag's
# current index digest with `docker buildx imagetools inspect python:3.12-slim-trixie`.
FROM python:3.12-slim-trixie@sha256:cb33f7f771ecec2ef1225cf39b159591a040391bd73e4c01f00fdfc4c47611d2

# /root/.local/bin holds uv + claude (installed by system/scripts/setup_system.sh); put
# it on PATH for every build layer and at runtime.
ENV PATH="/root/.local/bin:$PATH"

# Every toolchain version pin (Claude Code, Codex, Node, pi, opencode, ...) lives
# in system/scripts/setup_system.sh and nowhere in this file. An `ARG`/`ENV`
# pin here would persist into the image's process environment, where a live
# re-run of setup_system.sh (the update apply) would read it over the merged
# tree's default and silently reinstall the image's version.

# System toolchain (repo-independent). Shared verbatim with the Lima provider,
# which runs this exact script in the VM. setup_system.sh installs the system
# toolchain AND invokes the sibling installers, so every provisioning path --
# docker-built images, Lima VMs, and the update apply's live re-run -- gets every
# global binary from one common script; system/test_provisioner_single_entry.py
# holds it to that.
# Copied with its siblings _provision_guard.sh and _download.sh (which
# setup_system.sh sources via `dirname "$0"`) and those installers (which it
# invokes the same way) and nothing else, so this expensive, stable layer
# caches against these scripts + pinned versions, not application source.
# Each installer is the single source of truth for its version pin and
# per-arch sha256s (but Claude Code's: setup_system.sh pins its version and the
# release manifest lists its sha256s), and stays installed under
# /usr/local/bin/default-workspace-template-install-* so it is runnable by hand
# if a binary ever goes missing (the scan gate's error names its command).
# Caching tradeoff: a pin bump in any installer rebuilds the whole
# system-toolchain layer rather than an installer-only layer -- accepted so a
# single common script covers every provider.

# Pin every apt operation (this build and all runtime installs) to the
# committed archive snapshot timestamp. Runs before any apt usage so the
# system-toolchain layer below resolves against the frozen universe; the
# script and timestamp ride their own COPY so a T bump invalidates exactly
# the layers that depend on package versions.
COPY system/scripts/write_apt_sources.sh /usr/local/bin/default-workspace-template-write-apt-sources
COPY .mngr/apt-snapshot-timestamp /etc/default-workspace-template-apt-snapshot-timestamp
RUN chmod +x /usr/local/bin/default-workspace-template-write-apt-sources \
    && default-workspace-template-write-apt-sources "$(cat /etc/default-workspace-template-apt-snapshot-timestamp)"

COPY system/scripts/setup_system.sh /usr/local/bin/default-workspace-template-setup-system
COPY system/scripts/_provision_guard.sh /usr/local/bin/_provision_guard.sh
COPY system/scripts/_download.sh /usr/local/bin/_download.sh
COPY system/scripts/install_claude_code.sh /usr/local/bin/default-workspace-template-install-claude-code
COPY system/scripts/install_secret_scanners.sh /usr/local/bin/default-workspace-template-install-secret-scanners
COPY system/scripts/agy_install.sh /usr/local/bin/default-workspace-template-install-agy
COPY system/scripts/install_grok.sh /usr/local/bin/default-workspace-template-install-grok
COPY system/scripts/install_earlyoom.sh /usr/local/bin/default-workspace-template-install-earlyoom
COPY system/scripts/install_agent_plugins.sh /usr/local/bin/default-workspace-template-install-agent-plugins
RUN chmod +x /usr/local/bin/default-workspace-template-setup-system /usr/local/bin/default-workspace-template-install-claude-code /usr/local/bin/default-workspace-template-install-secret-scanners /usr/local/bin/default-workspace-template-install-agy /usr/local/bin/default-workspace-template-install-grok /usr/local/bin/default-workspace-template-install-earlyoom /usr/local/bin/default-workspace-template-install-agent-plugins && default-workspace-template-setup-system

# /var/cache/user is the off-volume cache target, pinned via ENV so BOTH the
# build layers below (dependency pre-warm) and the runtime container cache to
# the same image-layer path: warm caches stay baked into the image instead of
# landing under /home/user (where the runtime mount would shadow them), and
# runtime installs reuse them. The seed script additionally symlinks ~/.cache
# here so even non-XDG-aware tools land off-volume. Caches are never backed up.
# Every venv's files live beside the uv cache too, in /var/cache/user/venvs (each
# .venv is a link there; see system/scripts/workspace_bare_scripts/venv_links.py),
# so uv hardlinks them from the cache rather than copying across filesystems.
ENV XDG_CACHE_HOME=/var/cache/user
ENV UV_CACHE_DIR=/var/cache/user/uv
ENV npm_config_cache=/var/cache/user/npm

# Pre-COPY manifest layer.
# Copies only the dependency manifests (no application source) so the
# expensive dependency install below caches against dependency-manifest
# changes only. Application code edits land on the `COPY . /home/user/workspace/`
# further down -- they do not invalidate the cache here.
WORKDIR /home/user/workspace/

# Root + per-workspace-member pyproject.toml + uv.lock.
COPY pyproject.toml uv.lock /home/user/workspace/
COPY system/libs/bootstrap/pyproject.toml /home/user/workspace/system/libs/bootstrap/pyproject.toml
COPY system/services/share_gateway/pyproject.toml /home/user/workspace/system/services/share_gateway/pyproject.toml
COPY system/libs/github_sync/pyproject.toml /home/user/workspace/system/libs/github_sync/pyproject.toml
COPY system/apps/system_interface/pyproject.toml /home/user/workspace/system/apps/system_interface/pyproject.toml
COPY system/apps/chat/pyproject.toml /home/user/workspace/system/apps/chat/pyproject.toml
COPY system/apps/getting_started/pyproject.toml /home/user/workspace/system/apps/getting_started/pyproject.toml
COPY system/apps/files/pyproject.toml /home/user/workspace/system/apps/files/pyproject.toml
COPY system/libs/routines/pyproject.toml /home/user/workspace/system/libs/routines/pyproject.toml
COPY system/apps/routines/pyproject.toml /home/user/workspace/system/apps/routines/pyproject.toml

# Frontend npm manifests (the workspace root's lockfile + package.json, and each member's
# package.json) -- install needs only these, plus the workspace's npm config
# (.npmrc), which turns off onnxruntime-node's CUDA download.
COPY system/package.json system/package-lock.json system/.npmrc /home/user/workspace/system/
COPY system/libs/workspace_ui/package.json /home/user/workspace/system/libs/workspace_ui/
COPY system/libs/workspace_voice/package.json /home/user/workspace/system/libs/workspace_voice/
COPY system/apps/system_interface/frontend/package.json /home/user/workspace/system/apps/system_interface/frontend/
COPY system/apps/chat/frontend/package.json /home/user/workspace/system/apps/chat/frontend/
COPY system/apps/getting_started/frontend/package.json /home/user/workspace/system/apps/getting_started/frontend/
COPY system/apps/onboarding_checklist/frontend/package.json /home/user/workspace/system/apps/onboarding_checklist/frontend/
COPY system/apps/screen/frontend/package.json /home/user/workspace/system/apps/screen/frontend/
COPY system/apps/files/frontend/package.json /home/user/workspace/system/apps/files/frontend/
COPY system/apps/routines/frontend/package.json /home/user/workspace/system/apps/routines/frontend/
COPY system/apps/style_guide/frontend/package.json /home/user/workspace/system/apps/style_guide/frontend/
COPY system/apps/system_monitor/frontend/package.json /home/user/workspace/system/apps/system_monitor/frontend/

# Dependency install (manifests only). Shared verbatim with the Lima provider.
# Copied with its sibling _mngr_git_auth.sh (which it sources via `dirname "$0"`).
#
# While pyproject.toml pins mngr from the private mngr-internal repo, this RUN
# and the workspace build below carry a `--mount=type=secret` of the credential
# the creator hands the build (`mngr_internal_git_token`, see the build_arg in
# .mngr/settings.toml); system/scripts/set_mngr_pin.py adds the mount with such
# a pin and removes it with a public one, because a mount needs BuildKit, which
# a public pin must not require. Never edit those lines by hand. The mount is
# optional (an unset creator-side env var mounts an empty file, which the auth
# helper treats as absent), and the secret never lands in a layer.
COPY system/scripts/install_dependencies.sh /usr/local/bin/default-workspace-template-install-dependencies
COPY system/scripts/_mngr_git_auth.sh /usr/local/bin/_mngr_git_auth.sh
# The venv-link helper the install runs before its sync, at the path it runs it from.
COPY system/scripts/workspace_bare_scripts/venv_links.py /home/user/workspace/system/scripts/workspace_bare_scripts/venv_links.py
RUN chmod +x /usr/local/bin/default-workspace-template-install-dependencies && default-workspace-template-install-dependencies

# End pre-COPY manifest layer. Source-changing layers begin below.

COPY . /home/user/workspace/

# Build the workspace from full source. Shared verbatim with the Lima provider.
# With a private pin, set_mngr_pin.py gives this RUN the same secret mount as
# the dependency install above: the mngr tool install and the venv sync fetch
# mngr from the pin.
RUN bash /home/user/workspace/system/scripts/build_workspace.sh

# Move the baked workspace off the volume mount path so the shipped
# image has /home/user/workspace/ EMPTY. At runtime, /home/user is a persistent
# volume mount; any image-layer content sitting at /home/user/workspace/ would
# be shadowed by the mount. /docker_build_code holds the workspace
# until first boot, where the post-host-create seed step (see below)
# atomically relocates it onto the volume. The empty directory is recreated
# here because it is the WORKDIR of every later step: docker's builder would
# create it for the next step itself, but a builder that runs the steps one
# container at a time (Modal, through offload in CI) refuses to start a step
# whose working directory is gone.
RUN mv /home/user/workspace /docker_build_code && mkdir /home/user/workspace

# The user-data layout: the per-host persistent volume mounts at /home/user
# (the ONE persistent tree -- workspace checkout, worktrees, mngr state at
# ~/.mngr, dotfiles), and root's home moves there so $HOME, passwd, and
# sshd's authorized_keys lookup all agree at RUNTIME. This is deliberately
# the LAST build step: every earlier layer must keep HOME=/root so the
# build-time toolchain (uv, claude, uv-tool shims from setup_system and
# build_workspace) lands in /root/.local -- image content, reachable via the
# ENV PATH at the top -- and never under /home/user, where the runtime mount
# would shadow it. Direct passwd edit rather than `usermod -d`: usermod
# refuses to modify a user with running processes (exit 8), and root always
# has one in a build container (this very shell) or a live VM.
RUN sed -i 's|^root:\([^:]*:[^:]*:[^:]*:[^:]*\):/root:|root:\1:/home/user:|' /etc/passwd \
    && grep -q '^root:.*:/home/user:' /etc/passwd \
    && mkdir -p /home/user /var/cache/user

# Install the first-boot seed script at a stable image-layer path. It
# has to live OUTSIDE /home/user (the volume mount path) so the runtime
# mount does not shadow it, and OUTSIDE /docker_build_code (which the
# seed itself cleans up after relocating). /usr/local/bin/ is on PATH,
# is image-layer, and survives the bake-and-relocate dance.
#
# mngr invokes this script synchronously via the `post_host_create_command`
# create-template hook (see .mngr/settings.toml) after the host is online
# but before any agent work_dir setup -- the seed therefore has the
# volume mount, the home-skeleton dance, and sshd all in place, and
# completes before anything else writes to /home/user/workspace.
#
# The seed/relocate dance is docker-volume-specific; the Lima provider does
# not use it (the project syncs straight onto the VM's btrfs /home/user/.mngr disk).
#
# Source mode bits are already +x; chmod is defensive in case the file
# is checked out without exec bits.
COPY system/scripts/default_workspace_template_seed.sh /usr/local/bin/default-workspace-template-seed
RUN chmod +x /usr/local/bin/default-workspace-template-seed

# The container start hook mngr's self-healing entrypoint runs, detached, on
# every container start once sshd is back (mngr's CONTAINER_START_HOOK_PATH).
# It relaunches the services agent after a restart docker's policy made on its
# own (an OOM kill, a daemon restart, a VM reboot), so the workspace recovers
# without the desktop app; see the script's own comment for what it skips.
COPY system/scripts/minds_container_start_hook.sh /usr/local/bin/mngr-container-start-hook
RUN chmod +x /usr/local/bin/mngr-container-start-hook
