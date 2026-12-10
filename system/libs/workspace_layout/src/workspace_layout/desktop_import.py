"""Bringing another workspace's desktops into this one (``POST /api/desktops/import``): the desktops themselves, the
visitors they were made for, and each person's arrangement of them, carried for that person's browsers to take up.

A browser is a new client in every workspace it opens (Imbue Studio keeps one browser id per workspace hostname), so
an arrangement cannot be handed to the clients that made it. It is carried per person instead, and handed once: the
first browser of that person here starts from what they last had, and any later one starts as a new browser does, so
nothing suggests that arrangements are kept in step across devices.
"""

from typing import Final

from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import visiting_user_id
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from pydantic import AwareDatetime
from pydantic import Field

from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import StoredWindowPath

_USER_PARTICIPANT_PREFIX: Final[str] = "user:"


class CarriedArrangement(FrozenModel):
    """What one person last had: the desktop they were on, their layout of each desktop, and where their page of
    each independent window was."""

    participant: ParticipantKey = Field(
        description="Whose it is: ``owner`` for the workspace owner, ``user:<user_id>`` for a visitor"
    )
    active_desktop: DesktopId | None = Field(description="The desktop they were last on; None when unknown")
    layout_by_desktop_id: dict[DesktopId, DesktopLayout] = Field(description="Their layout of each desktop they had")
    window_path_by_window_id: dict[WindowId, StoredWindowPath] = Field(
        description="Their path and title in each independent window they had driven"
    )


class ImportedVisitor(FrozenModel):
    """A signed-in visitor the other workspace made a desktop for, so they land on it here."""

    user_id: UserId = Field(description="The visitor's account")
    desktop_id: DesktopId = Field(description="The desktop made for them, which they own")
    email: str | None = Field(description="Their verified email as the other workspace last saw it")
    display_name: str | None = Field(description="Their display name as the other workspace last saw it")
    last_seen: AwareDatetime = Field(description="When a client of theirs last arrived there")


class DesktopImportBody(FrozenModel):
    """The body of ``POST /api/desktops/import``: everything the import replaces this workspace's desktops with."""

    desktops: tuple[Desktop, ...] = Field(
        min_length=1, description="The desktops, in display order, each with its owner, shortcuts and windows"
    )
    default_theme: str | None = Field(description="The workspace's default theme; None wears the standard one")
    theme_by_desktop_id: dict[DesktopId, str] = Field(description="Each desktop that wears its own theme")
    offered_shortcut_targets: tuple[ShortcutTarget, ...] | None = Field(
        description="The default shortcuts the other workspace had offered, so one its user took off stays off and "
        "only an app it never had gets its default shortcuts; None when it kept no readable record"
    )
    visitors: tuple[ImportedVisitor, ...] = Field(description="The visitors the desktops were made for")
    arrangements: tuple[CarriedArrangement, ...] = Field(description="Each person's arrangement, at most one each")


class UninstalledTheme(FrozenModel):
    """A theme an import named that this workspace does not have, so the standard one is worn instead."""

    desktop_id: DesktopId | None = Field(description="The desktop that wore it; None for the workspace's default")
    theme: str = Field(description="The theme's id")


class DesktopImportAnswer(FrozenModel):
    """What an import did."""

    desktop_ids: tuple[DesktopId, ...] = Field(description="The desktops the workspace now has, in display order")
    rearranged_client_ids: tuple[ClientId, ...] = Field(
        description="The clients already known here that were given their person's arrangement, one per person"
    )
    carried_until: AwareDatetime = Field(
        description="Until when the first browser of a person with none known here still starts from their arrangement"
    )
    uninstalled_themes: tuple[UninstalledTheme, ...] = Field(
        description="The themes the import named that are not installed here, each worn as the standard one"
    )


@pure
def arrangement_participant_of_client(record: ClientRecord) -> ParticipantKey | None:
    """Whose arrangement a client takes: a visitor's own (their client records their user id), the owner's for one
    of the owner's (under either of the owner's keys), and none for a visiting agent's or any other."""
    if record.user_id is not None:
        return ParticipantKey(f"{_USER_PARTICIPANT_PREFIX}{record.user_id}")
    if record.participant is None or record.participant == OWNER_PARTICIPANT_KEY:
        return OWNER_PARTICIPANT_KEY
    if record.participant.startswith(_USER_PARTICIPANT_PREFIX):
        return OWNER_PARTICIPANT_KEY
    return None


@pure
def arrangement_participant_of_identity(identity: RequestIdentity) -> ParticipantKey | None:
    """Whose arrangement a requester's new client takes, by the rule of ``arrangement_participant_of_client``."""
    if is_owner_participant(identity):
        return OWNER_PARTICIPANT_KEY
    user_id = visiting_user_id(identity)
    if user_id is not None:
        return ParticipantKey(f"{_USER_PARTICIPANT_PREFIX}{user_id}")
    return None
