"""What the Changes app's routes exchange."""

from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel


class HealthResponse(FrozenModel):
    status: str = Field(description="Always 'ok'")
    is_frontend_built: bool = Field(description="Whether the page's bundle has been built")


class Viewer(FrozenModel):
    key: str = Field(description="The viewer's participant key")
    is_owner: bool = Field(description="Whether the viewer is the workspace's owner (who alone may edit)")


class AppRow(FrozenModel):
    app_id: str = Field(description="app:<name>, skill:<name>, or studio")
    name: str = Field(description="Its display name")
    group: str = Field(description="Apps, Skills or Studio")
    is_removed: bool = Field(description="Whether it no longer exists in the workspace")
    newest_at: int = Field(description="When its newest shown change was made, seconds since the epoch; 0 for none")
    has_icon: bool = Field(default=False, description="Whether /api/icons/<app id> serves its icon")


class Asker(FrozenModel):
    key: str = Field(description="Who asked, as the filter keys them (the viewer's own requests share one key)")
    label: str = Field(description="'you' for the viewer, else their name")


class ChangeRow(FrozenModel):
    change_id: str = Field(description="<commit>:<app id>, unique per row")
    commit: str = Field(description="The commit's full id")
    app_id: str = Field(description="The app the change is listed under")
    at: int = Field(description="When it was made, seconds since the epoch")
    text: str = Field(description="The sentence; for a hidden change with none, the commit's first line")
    sentence: str = Field(description="The sentence someone wrote for it; empty for none")
    is_hidden: bool = Field(description="Whether it is a behind-the-scenes change")
    asker: Asker = Field(description="Who asked")
    is_edited: bool = Field(description="Whether a person edited the note")


class SeenMarker(FrozenModel):
    commit: str = Field(description="The newest change the viewer has seen in the app")
    at: int = Field(description="That change's time, for when the commit is no longer listed")


class ChangesListing(FrozenModel):
    viewer: Viewer = Field(description="Who is looking")
    apps: tuple[AppRow, ...] = Field(description="Every app with at least one change")
    changes: tuple[ChangeRow, ...] = Field(description="Every listed change, newest first")
    seen: dict[str, SeenMarker] = Field(description="The viewer's seen marker per app; absent for a first visit")
    now: int = Field(description="The server's time, seconds since the epoch")


class SeenRequest(FrozenModel):
    app_id: str = Field(description="The app the viewer left")


class CommitDetail(FrozenModel):
    commit: str = Field(description="The commit's full id")
    short_commit: str = Field(description="Its short id")
    message: str = Field(description="The commit's original message, in full")


class NoteEdit(FrozenModel):
    app_id: str = Field(description="The app whose entry is edited")
    text: str = Field(description="The sentence; required when shown")
    show: bool = Field(description="Whether the change is shown")
