"""Backup configuration loading: optional user settings + the secrets restic runs on.

Two on-disk inputs, both optional from the service's point of view:

- `data/system/backup.toml` -- purely *user* settings (interval, retention,
  excludes). Entirely optional: when absent the service runs on built-in
  defaults. Loading is deliberately tolerant: unknown keys (including the
  `[snapshot]` section old bootstraps keep writing forever) and malformed
  values produce log warnings and fall back to defaults -- they never crash
  the service and never block the remaining valid settings from applying.
  Rides the opt-in GitHub sync of runtime/ when that is enabled.
- `data/.secrets/restic.env` -- restic's repository address + all secrets
  (`RESTIC_REPOSITORY`, `RESTIC_PASSWORD`, and any backend credentials restic
  reads from the environment: `RESTIC_REST_USERNAME` / `RESTIC_REST_PASSWORD`
  for Imbue Studio's backup store, or e.g. `AWS_ACCESS_KEY_ID` /
  `AWS_SECRET_ACCESS_KEY` for an S3 backend). Written by the workspace's
  `backup-setup` program, or injected whole by an Imbue Studio from before it;
  a missing file simply means backups are not configured. Gitignored.

Snapshot mechanics are NOT configuration: see `host_backup.capabilities`,
which the service detects in memory at startup.
"""

import os
import tomllib
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field, ValidationError

from host_backup.capabilities import BackupCapabilities
from host_backup.capabilities import (
    SnapshotMethod as SnapshotMethod,  # compat re-export
)

BACKUP_TOML_PATH: Final[Path] = Path("data/system/backup.toml")
RESTIC_ENV_PATH: Final[Path] = Path("data/.secrets/restic.env")
PRUNE_TIMESTAMP_PATH: Final[Path] = Path("data/.state/last-restic-prune")
SLOW_BACKUP_NOTICE_TIMESTAMP_PATH: Final[Path] = Path(
    "data/.state/last-slow-backup-notice"
)
# Resolved from this file because the service's directory depends on the
# workspace's layout (an injected update lands wherever the old one lived).
HOST_BACKUP_README_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "README.md"

# Top-level backup.toml keys that are known-stale rather than unknown: old
# bootstraps rewrite a `[snapshot]` section into backup.toml on every boot
# forever. It is ignored (capabilities are detected at runtime instead), at
# debug level so it doesn't spam warnings on every reload.
_KNOWN_STALE_KEYS: Final[tuple[str, ...]] = ("snapshot",)


class BackupConfigError(ValueError):
    """Raised when restic.env cannot be read (backup.toml loading never raises)."""


class RetentionSettings(FrozenModel):
    """Restic forget retention policy."""

    keep_hourly: int = Field(
        default=24, description="How many hourly snapshots to retain"
    )
    keep_daily: int = Field(
        default=30, description="How many daily snapshots to retain"
    )
    keep_weekly: int = Field(
        default=12, description="How many weekly snapshots to retain"
    )
    keep_monthly: int = Field(
        default=24, description="How many monthly snapshots to retain"
    )
    prune_interval_hours: float = Field(
        default=24.0,
        description="Minimum gap between successive `restic prune` runs",
    )
    restore_marker_max_age_days: float = Field(
        default=7.0,
        description=(
            "How long to keep the Imbue Studio restore-marker snapshots (`pre-restore` / "
            "`restored`) that the retention forget protects from thinning. Older "
            "ones are forgotten so they don't accumulate without bound. Set to 0 "
            "to keep them forever."
        ),
    )


class BackupConfig(FrozenModel):
    """User-tunable backup settings loaded (tolerantly) from data/system/backup.toml."""

    backup_interval_seconds: float = Field(
        default=3600.0,
        description="Wall-clock interval between backup ticks",
    )
    minimum_backup_gap_seconds: float = Field(
        default=60.0,
        description=(
            "Hard floor on the gap between successive backup attempts (prevents "
            "error-log spam under pathological config-change cycles)"
        ),
    )
    config_poll_interval_seconds: float = Field(
        default=15.0,
        description="Mtime poll interval for backup.toml + restic.env",
    )
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    excludes: tuple[str, ...] = Field(
        default=(
            "**/.venv",
            "**/node_modules",
            "**/__pycache__",
            "**/.pytest_cache",
            "**/.ruff_cache",
            "**/target",
            "**/dist",
            "**/build",
            "**/.next",
            "**/.cache",
            # Rust keeps its regenerable caches inside ~/.cargo and ~/.rustup
            # (no env-var cache/data split like npm/uv have), so the cache
            # subdirs are excluded here while the user-data parts -- installed
            # binaries in ~/.cargo/bin, config/credentials, and rustup's
            # settings.toml (which names the default toolchain, letting a
            # restored workspace reinstall it on demand) -- ride the backup.
            "**/.cargo/registry",
            "**/.cargo/git",
            "**/.rustup/toolchains",
            "**/.rustup/downloads",
            # The runtime grok unpacks (about 380 MB) at its first start when it is missing.
            "**/.grok/runtime",
            # Provisioning-owned: mngr rewrites authorized_keys on every
            # start/restore, and restoring an old copy onto a new host would
            # lock the tooling out.
            "**/.ssh/authorized_keys",
            # Reserved space the disk-ballast service rewrites whenever the disk has room.
            "**/data/.state/disk_ballast",
            # The update apply's pre-apply copies: the mngr tool's environment,
            # node_modules and the built bundles, which are exactly what the
            # globs above exclude everywhere else. They are also only
            # meaningful to an apply on this container, and the emergency exit
            # keeps them indefinitely -- so without this every hourly tick
            # would sweep a tool environment and a node_modules tree.
            "**/data/.state/update-apply/snapshots",
            # A throwaway instance's writable copies of an app's data (a preview,
            # or a test run against a copy) and its scratch directory. The data
            # they copy is backed up where it lives, and one app's store can run
            # to many GB. The instance's own state beside them (instance.json,
            # its logs) is kept, so a restored workspace can still tear the
            # instance down.
            "**/data/.state/isolated-instances/*/copies",
            "**/data/.state/isolated-instances/*/scratch",
        ),
        description="Glob patterns passed to `restic backup --exclude=...`",
    )
    extra_excludes: tuple[str, ...] = Field(
        default=(),
        description=(
            "Glob patterns excluded on top of `excludes`, so a pattern can be added "
            "without restating the defaults (setting `excludes` replaces them)"
        ),
    )
    slow_backup_threshold_seconds: float = Field(
        default=300.0,
        description=(
            "A `restic backup` that takes longer than this records a `backup_slow` "
            "event, at most once a day"
        ),
    )
    verification_disabled: bool = Field(
        default=False,
        description=(
            "Whether the Imbue Studio app's exec-based verification of this "
            "workspace's backup service is turned off. Written by the app (per "
            "workspace, from its backups panel) and read back by it; the backup "
            "service itself keeps backing up regardless"
        ),
    )

    @property
    def effective_excludes(self) -> tuple[str, ...]:
        return self.excludes + self.extra_excludes


def load_backup_config(path: Path = BACKUP_TOML_PATH) -> BackupConfig:
    """Load backup.toml tolerantly; always returns a usable config.

    Absent file -> all defaults. Unparseable file -> warning + all defaults.
    Unknown keys -> warning (debug for the known-stale `[snapshot]` section)
    and ignored. A field that fails validation -> warning and that field's
    default, while every other valid field still applies.
    """
    if not path.exists():
        return BackupConfig()
    try:
        raw = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        logger.warning("Ignoring unparseable backup config at {}: {}", path, e)
        return BackupConfig()
    return _build_backup_config_tolerantly(raw, source=str(path))


def _build_backup_config_tolerantly(
    raw: dict[str, object], *, source: str
) -> BackupConfig:
    """Build a BackupConfig from raw toml data, warning on (and skipping) bad input."""
    known_field_names = set(BackupConfig.model_fields)
    accepted: dict[str, object] = {}
    for key, value in raw.items():
        if key in _KNOWN_STALE_KEYS:
            logger.debug(
                "Ignoring stale `{}` section in {} (capabilities are detected at runtime)",
                key,
                source,
            )
            continue
        if key not in known_field_names:
            logger.warning("Ignoring unknown backup config key `{}` in {}", key, source)
            continue
        accepted[key] = value

    # Validate field-by-field so one malformed value cannot take down the
    # rest of the user's settings.
    valid: dict[str, object] = {}
    for key, value in accepted.items():
        try:
            candidate = BackupConfig.model_validate({key: value})
        except ValidationError as e:
            logger.warning(
                "Ignoring invalid backup config value for `{}` in {}: {}",
                key,
                source,
                e,
            )
            continue
        valid[key] = getattr(candidate, key)
    return BackupConfig.model_validate(valid)


def parse_restic_env_file(content: str) -> dict[str, str]:
    """Parse a KEY=value env file (supports leading `export `, comments, blanks).

    Quoted values (single or double) are unquoted. No shell expansion is
    performed; this is the same envelope contract as bootstrap's host
    env file parser.
    """
    result: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        result[key] = value
    return result


def load_restic_env(path: Path = RESTIC_ENV_PATH) -> dict[str, str]:
    """Load restic.env into a dict. Returns {} if the file is absent."""
    if not path.exists():
        return {}
    try:
        return parse_restic_env_file(path.read_text())
    except OSError as e:
        raise BackupConfigError(f"Failed to read {path}: {e}") from e


def missing_required_restic_keys(env: dict[str, str]) -> list[str]:
    """Return the restic.env keys that must be present before a backup can run.

    `RESTIC_REPOSITORY` (the only source of the repository address) and
    `RESTIC_PASSWORD` are both required -- Imbue Studio always provisions a
    per-workspace password, so the repo is never empty-password here. Backend
    credentials (e.g. `AWS_*`) are intentionally not required: which ones are
    needed depends on the `RESTIC_REPOSITORY` backend, so restic itself
    reports a clear error if a required one is missing.
    """
    return [key for key in ("RESTIC_REPOSITORY", "RESTIC_PASSWORD") if not env.get(key)]


def get_events_dir() -> Path | None:
    """Return $MNGR_AGENT_STATE_DIR/events/backup or None if state dir is unset."""
    state_dir = os.environ.get("MNGR_AGENT_STATE_DIR", "")
    if not state_dir:
        return None
    return Path(state_dir) / "events" / "backup"


def service_events_dir_pointer_path() -> Path | None:
    """Host-stable path where the running service publishes its events dir.

    The `host-backup` service inherits the *primary* agent's
    `MNGR_AGENT_STATE_DIR`, so its events land under the primary agent's state
    dir. A non-primary agent that runs `host-backup-now` cannot derive that
    path from its own environment. Every agent on a host shares `MNGR_HOST_DIR`,
    so the service records where it writes here for any caller to read back.
    """
    host_dir = os.environ.get("MNGR_HOST_DIR", "")
    if not host_dir:
        return None
    return Path(host_dir) / "host_backup" / "service_events_dir"


def publish_service_events_dir(events_dir: Path | None) -> None:
    """Record the service's resolved events dir to the host-stable pointer.

    Called once by the runner at startup. Best-effort: a missing `MNGR_HOST_DIR`
    (or an unwritable host dir) just means `host-backup-now` falls back to its
    own events dir, which is correct whenever the caller *is* the primary agent.
    """
    pointer = service_events_dir_pointer_path()
    if pointer is None or events_dir is None:
        return
    try:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(events_dir))
    except OSError as e:
        logger.warning(
            "Could not publish host_backup events dir pointer at {}: {}", pointer, e
        )


def resolve_service_events_dir() -> Path | None:
    """Resolve where the `host-backup` service writes its events.

    Prefers the pointer the service published (correct even when the caller is a
    non-primary agent whose own state dir differs). Falls back to this process's
    own events dir when no pointer exists yet -- unchanged behaviour, and correct
    when the caller is the primary agent.
    """
    pointer = service_events_dir_pointer_path()
    if pointer is not None:
        try:
            recorded = pointer.read_text().strip()
        except OSError:
            recorded = ""
        if recorded:
            return Path(recorded)
    return get_events_dir()


# Backwards-compatibility shims for pre-refactor bootstraps.
#
# Old workspaces keep their old `system/libs/bootstrap` forever (the Imbue Studio backup
# update mechanism replaces only `system/services/host_backup/**`), and that old
# bootstrap imports the names below from this module at container boot --
# a missing name would crash boot before supervisord starts. Each shim is a
# harmless no-op: templates are no longer written and `[snapshot]` is no
# longer maintained in backup.toml. Removable once every pre-refactor host
# has rotated out.

# Old bootstraps construct this to describe the detected snapshot mechanism;
# the capabilities model still carries every field they pass.
SnapshotSettings = BackupCapabilities


def merge_snapshot_into_existing_toml(
    existing_text: str, snapshot: BackupCapabilities
) -> str:
    """Compat no-op: returns the existing text unchanged (never rewrites `[snapshot]`)."""
    return existing_text


def render_default_backup_toml(snapshot: BackupCapabilities) -> str:
    """Compat shim: renders a comment-only pointer instead of a real default config."""
    return (
        "# Optional user settings for the host_backup service (interval, retention,\n"
        "# excludes). All settings have built-in defaults; this file may be deleted.\n"
        "# Snapshot mechanics are detected by the service at runtime and are not\n"
        "# configured here. See system/services/host_backup/README.md.\n"
    )


def write_default_restic_env_template(path: Path = RESTIC_ENV_PATH) -> bool:
    """Compat no-op: no restic.env template is written (the workspace's ``backup-setup`` program writes the file)."""
    return False
