"""Whose a desktop is (the multiplayer spec, section 8.1): the rules over a ``Desktop``'s ``owner`` and a request's
identity that the routes and the agent ops share. A desktop with no owner is the workspace owner's, under either
of the owner's keys; any other is its owner's alone. Pure functions, kept apart from the desktop editor so that one
stays a function of the records alone.
"""

from collections.abc import Mapping
from collections.abc import Sequence
from typing import Final

from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop

from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import participant_key_of
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.errors import DesktopValueError

# How a visiting agent's participant key starts (``participant_key_of``): ``agent:<agent id>``.
_AGENT_KEY_PREFIX: Final[str] = "agent:"


@pure
def is_desktop_owned_by(desktop: Desktop, identity: RequestIdentity) -> bool:
    """Whether the desktop is the requester's own (the multiplayer spec, section 8.1): a desktop with no owner is
    the workspace owner's, under either of the owner's keys, and any other is its owner's alone."""
    if desktop.owner is None:
        return is_owner_participant(identity)
    return desktop.owner == participant_key_of(identity)


@pure
def desktop_owner_keys(desktop: Desktop, workspace_owner_key: ParticipantKey) -> frozenset[ParticipantKey]:
    """The participant keys the desktop owner's clients may be recorded under: both of the workspace owner's for a
    desktop with no owner (their clients carry the synthetic ``owner`` key until the workspace is shared), the one
    key otherwise."""
    if desktop.owner is None or desktop.owner in (workspace_owner_key, OWNER_PARTICIPANT_KEY):
        return frozenset((workspace_owner_key, OWNER_PARTICIPANT_KEY))
    return frozenset((desktop.owner,))


@pure
def owners_clients_newest_first(
    desktop: Desktop, workspace_owner_key: ParticipantKey, clients: Sequence[ClientRecord]
) -> tuple[ClientRecord, ...]:
    """The desktop owner's clients, the most recently seen first: whose layout a viewer of the desktop is shown
    (the multiplayer spec, section 8.3)."""
    keys = desktop_owner_keys(desktop, workspace_owner_key)
    owned = [client for client in clients if client.participant in keys]
    return tuple(sorted(owned, key=lambda client: client.last_seen, reverse=True))


@pure
def desktop_owner_of(identity: RequestIdentity) -> ParticipantKey | None:
    """The ``owner`` a desktop the requester creates is written with: none for the workspace owner (whose desktops
    carry no key, as every desktop from before the key was kept), else the requester's key."""
    return None if is_owner_participant(identity) else participant_key_of(identity)


@pure
def shortcut_holder_of(identity: RequestIdentity) -> ParticipantKey:
    """Whose shortcuts a request reads and edits (the per-person desktop icons plan): the workspace owner's list is
    kept under ``owner`` whichever of the owner's keys the request carries; anyone else's under their own key."""
    return OWNER_PARTICIPANT_KEY if is_owner_participant(identity) else participant_key_of(identity)


@pure
def shortcut_holder_of_desktop(desktop: Desktop) -> ParticipantKey:
    """Whose shortcuts a desktop's backdrop draws: its owner's, the workspace owner's for a desktop with none."""
    return desktop.owner if desktop.owner is not None else OWNER_PARTICIPANT_KEY


@pure
def shortcut_holder_of_client(client: ClientRecord | None) -> ParticipantKey:
    """Whose shortcuts an op aimed at a client reads and edits, the same person ``shortcut_holder_of`` names for a
    request from that client: the visiting user it last arrived as, else the visiting agent it arrived as, else the
    workspace owner (whose clients record no user under either of the owner's keys, as a client from before the
    record kept one does not)."""
    if client is None:
        return OWNER_PARTICIPANT_KEY
    if client.user_id is not None:
        return ParticipantKey(f"user:{client.user_id}")
    if client.participant is not None and client.participant.startswith(_AGENT_KEY_PREFIX):
        return client.participant
    return OWNER_PARTICIPANT_KEY


@pure
def visitor_desktop_owners(records: Sequence[UserRecord]) -> dict[DesktopId, ParticipantKey]:
    """Each desktop the shell made for a signed-in visitor, by id, with the key of the visitor it was made for."""
    return {record.desktop_id: ParticipantKey(f"user:{record.user_id}") for record in records}


@pure
def with_visitor_owners(
    desktops: Sequence[Desktop], owner_by_desktop_id: Mapping[DesktopId, ParticipantKey]
) -> tuple[Desktop, ...]:
    """The desktops, each one with no owner that ``owner_by_desktop_id`` names now carrying that owner: a visitor's
    desktop seeded before desktops carried an owner would otherwise read as the workspace owner's."""
    return tuple(
        desktop.model_copy_update(to_update(desktop.field_ref().owner, owner_by_desktop_id[desktop.id]))
        if desktop.owner is None and desktop.id in owner_by_desktop_id
        else desktop
        for desktop in desktops
    )


@pure
def reordered_desktops(
    desktops: Sequence[Desktop], ordered_own_ids: Sequence[DesktopId], identity: RequestIdentity
) -> tuple[Desktop, ...]:
    """The desktops with the requester's own in the order ``ordered_own_ids`` gives, which must name exactly those
    (raises DesktopValueError otherwise); every other desktop keeps its place (the multiplayer spec, section 8.2)."""
    own_by_id = {desktop.id: desktop for desktop in desktops if is_desktop_owned_by(desktop, identity)}
    if len(set(ordered_own_ids)) != len(ordered_own_ids) or set(ordered_own_ids) != set(own_by_id):
        raise DesktopValueError(
            f"The order must name each of your desktops once ({', '.join(sorted(own_by_id))}), "
            f"not {', '.join(ordered_own_ids)}"
        )
    ordered_own = iter(ordered_own_ids)
    return tuple(own_by_id[next(ordered_own)] if desktop.id in own_by_id else desktop for desktop in desktops)
