class WorkspaceBackupsError(Exception):
    """Base class for everything this library raises."""


class BackupsNotConfiguredError(WorkspaceBackupsError):
    """The workspace has no ``restic.env`` in place, so it has no repository to act on."""

    def __init__(self) -> None:
        super().__init__("Backups are not set up for this workspace.")


class InvalidBackupSettingsError(WorkspaceBackupsError, ValueError):
    """A request names a backup setting this workspace does not take."""


class SnapshotsUnavailableError(WorkspaceBackupsError):
    """The repository's backups could not be listed: restic failed, or did not answer in time."""


class UnknownSnapshotError(WorkspaceBackupsError):
    """The repository holds no backup of the id a request names."""

    def __init__(self, snapshot_id: str) -> None:
        super().__init__(f"This workspace has no backup {snapshot_id}.")


class ExportRunningError(WorkspaceBackupsError):
    """Another export of this workspace is reserved or running."""

    def __init__(self) -> None:
        super().__init__("Another backup of this workspace is being downloaded.")


class UnknownExportError(WorkspaceBackupsError):
    """A request names an export that was never reserved, was already taken, or ran out."""

    def __init__(self) -> None:
        super().__init__(
            "This download is not one this workspace has ready; start it again."
        )


class NoRoomToExportError(WorkspaceBackupsError):
    """The scratch space an export stages its batches in has too little room."""

    def __init__(self, free_bytes: int, needed_bytes: int) -> None:
        super().__init__(
            f"This workspace needs {needed_bytes // (1024 * 1024)} MiB of free disk to prepare a download, "
            f"and has {free_bytes // (1024 * 1024)} MiB."
        )
        self.free_bytes = free_bytes
        self.needed_bytes = needed_bytes


class ExportPlanError(WorkspaceBackupsError, ValueError):
    """A backup's listing is not one an export can be planned from."""
