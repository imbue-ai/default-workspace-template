# system/services/

Background services with no tab of their own, supervised by supervisord
(anything that runs on a schedule and exits is a routine instead: the
`manage-routines` skill, `system/routines/`). They keep the workspace running --
backing it up, keeping tunnels alive, watching state -- without the user ever
needing to open them.

- `caretaker/` - The Caretaker's deterministic nightly check, run by the
  `caretaker` routine (`system/routines/caretaker.toml`, "Nightly check-up",
  on by default; it changes nothing until the user says yes to it).
- `share_gateway/` - The self-hosted sharing stack: while share materials are
  present it terminates the share's TLS in-container (caddy), enforces the
  owner's grants on every request, and keeps the outbound relay tunnel (frpc)
  up.
- `notification_outbox/` - The notification outbox: holds the inbox copy of
  every notification the workspace sends and delivers it to the workspace's
  own inbox app, retrying for up to 72 hours; with no inbox app it sends and
  keeps nothing, once a short grace after it starts is over.
- `host_backup/` - Continuous restic backup of the whole host directory to a
  remote repository.
- `env_converge/` - One-shot environment convergence on boot (deferred
  installs at the pinned apt snapshot).
- `agent-observer` (no directory: `system/supervisord.conf.d/agent-observer.conf`) - The
  workspace's one `mngr observe`, writing the agent lifecycle event file every
  chat instance follows.
- `oom_priority/` - The OOM-prevention machinery: priority bands, the shed
  ledger, and the earlyoom integration.

The app registry (`data/.state/apps.toml`) is announced to the minds desktop by
the shell itself (`system/apps/system_interface`, its `app_announcements` module),
which already watches the registry; there is no separate watcher service.

Each is a uv workspace member (the `system/services/*` glob) with its own
README; `agent-observer` is the one program on the list with neither, since it
is `mngr observe` under supervisord rather than code of ours. A background
service that exists solely to support one app does NOT go here -- it lives in
that app's folder under `system/apps/` and is named `<app>-<role>`, declared in
its own `system/supervisord.conf.d/<name>.conf`. The Screen's stack
(`screen-xorg`, `screen-pulse`, `screen-session`, `screen-neko`, the
`screen-stack` group) and its `screen-watch` event listener are such sidecars of
`system/apps/screen`; the standalone `xvfb` program the browser app filmed on is
gone with that app, so display `:99` is the Screen's.
