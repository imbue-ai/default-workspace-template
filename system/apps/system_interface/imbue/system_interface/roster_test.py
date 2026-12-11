import json
import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Any

import httpx
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import UserId
from workspace_layout.roster import PARTICIPANT_COLORS
from workspace_layout.roster import RosterDocument
from workspace_themes.workspace_color import RECIPE_VERSION
from workspace_themes.workspace_color import WorkspaceColorRecord
from workspace_themes.workspace_color import write_workspace_color

from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.model_update import to_update
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.avatar.designs import GUMMY_SEAL_DESIGN_ID
from imbue.system_interface.avatar.selection import AvatarSelectionStore
from imbue.system_interface.presence import PRESENCE_CONNECTED_WINDOW
from imbue.system_interface.presence import PresenceStore
from imbue.system_interface.profiles import ProfileResolver
from imbue.system_interface.profiles import picture_version_of
from imbue.system_interface.roster import RosterSource
from imbue.system_interface.roster import RosterWatch
from imbue.system_interface.roster import build_roster_announcer
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.share_grants import AgentGrantsReader
from imbue.system_interface.shell.share_grants import ShareGrantsReader
from imbue.system_interface.shell.share_grants import ShareIdentitiesReader
from imbue.system_interface.shell.testing import drain_messages
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.workspace_name import workspace_name_source
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_T0 = datetime(2026, 10, 22, 10, 0, 0, tzinfo=timezone.utc)
_BOB = RequestIdentity(owner=False, user_id="user-bob-4471", email="bob@example.com")
_DANA = RequestIdentity(owner=False, user_id="user-dana-7720", email="dana@partner.org")
_EVE = RequestIdentity(owner=False, user_id="user-eve-3301", email="eve@elsewhere.net")
_OWNER = RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com")
_ANONYMOUS_OWNER = RequestIdentity(owner=True)

_GRANTS = """\
[workspace]
users = ["user-bob-4471", "user-carol-1138"]
emails = ["friend@example.com"]
email_domains = ["partner.org"]
"""

_AGENT_GRANTS = """\
[[agents]]
agent_id = "va-0123456789abcdef0123456789abcdef"
name = "Josh's Claude"
public_key = "ssh-ed25519 AAAA"
fingerprint = "SHA256:x"
token_sha256 = "abc"
scope = "workspace"
granter = "user:user-owner-9c21"
created_at = "2026-10-22T09:00:00Z"
"""


def _source(tmp_path: Path) -> RosterSource:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "share.env").write_text("SHARE_BROKER_URL=https://broker.example\n")
    return RosterSource(
        presence=PresenceStore(directory=tmp_path / "presence"),
        profiles=ProfileResolver(cache_directory=tmp_path / "profiles", share_env_path=tmp_path / "no-share.env"),
        users=UserStore(state_directory=tmp_path / "state"),
        share_grants=ShareGrantsReader(
            share_env_path=secrets / "share.env", share_grants_path=secrets / "grants.toml"
        ),
        share_identities=ShareIdentitiesReader(share_identities_path=secrets / "share_identities.json"),
        agent_grants=AgentGrantsReader(agent_grants_path=secrets / "agent_grants.toml"),
        agent_last_seen_path=tmp_path / "state" / "agent_access" / "last_seen.json",
        workspace_name=workspace_name_source("Atlas", {}),
        avatar_selection=AvatarSelectionStore(state_directory=tmp_path / "state"),
        workspace_color_path=tmp_path / "state" / "workspace_color.json",
    )


def _keys(document: RosterDocument) -> list[str]:
    return [str(entry.key) for entry in document.participants]


def _agent_picture_url(source: RosterSource) -> str | None:
    agent = next(entry for entry in source.document(_T0).participants if entry.kind == "workspace_agent")
    return agent.profile_picture_url


def test_an_unshared_workspace_lists_the_anonymous_owner_and_the_workspace_agent(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.presence.heartbeat(_ANONYMOUS_OWNER, _T0)

    document = source.document(_T0 + timedelta(seconds=5))

    assert _keys(document) == ["owner", "workspace-agent"]
    owner, agent = document.participants
    assert (owner.display_name, owner.is_owner, owner.is_connected, owner.handle) == ("Owner", True, True, "Owner")
    assert owner.kind == "person" and owner.email is None
    assert (agent.display_name, agent.handle, agent.kind) == ("Atlas", "agent", "workspace_agent")
    assert agent.profile_picture_url is not None and agent.profile_picture_url.startswith("/api/avatars/")
    assert agent.is_connected is True


def test_the_characters_picture_address_moves_with_the_workspace_colour_and_a_bundled_designs_does_not(
    tmp_path: Path,
) -> None:
    """The character's picture is painted in the workspace colour, so a page holding the old one fetches the new."""
    source = _source(tmp_path)
    assert _agent_picture_url(source) == f"/api/avatars/imbue-character/icon.png?size=64&v={RECIPE_VERSION}-default"
    write_workspace_color(source.workspace_color_path, WorkspaceColorRecord(hex="#0b292b"))
    assert _agent_picture_url(source) == f"/api/avatars/imbue-character/icon.png?size=64&v={RECIPE_VERSION}-0b292b"
    source.avatar_selection.write(GUMMY_SEAL_DESIGN_ID)
    assert _agent_picture_url(source) == "/api/avatars/gummy-seal/icon.png?size=64"


def test_the_owners_key_is_the_synthetic_one_until_their_heartbeats_name_an_account(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.presence.heartbeat(_BOB, _T0)

    assert str(source.owner_key(_T0)) == "owner"
    source.presence.heartbeat(_OWNER, _T0)
    assert str(source.owner_key(_T0)) == "user:user-owner-9c21"


def test_a_shared_workspace_lists_the_owner_first_then_grants_invited_and_visiting_agents(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(_GRANTS)
    source.agent_grants.agent_grants_path.write_text(_AGENT_GRANTS)
    source.agent_last_seen_path.parent.mkdir(parents=True)
    source.agent_last_seen_path.write_text(
        json.dumps({"va-0123456789abcdef0123456789abcdef": (_T0 - timedelta(seconds=20)).isoformat()})
    )
    source.presence.heartbeat(_OWNER, _T0 - timedelta(hours=3))
    source.presence.heartbeat(_BOB, _T0, last_input_at=_T0 - timedelta(seconds=10))
    source.users.record_user(
        UserRecord(
            user_id=UserId("user-carol-1138"),
            desktop_id=DesktopId("carol"),
            desktop_name="Carol",
            email="carol@example.com",
            display_name="Carol",
            last_seen=_T0,
        )
    )

    document = source.document(_T0)

    assert _keys(document) == [
        "user:user-owner-9c21",
        "user:user-bob-4471",
        "user:user-carol-1138",
        "email:friend@example.com",
        "agent:va-0123456789abcdef0123456789abcdef",
        "workspace-agent",
    ]
    owner, bob, carol, friend, claude, agent = document.participants
    # No connector: a person is named after their email's local part, a visitor after what their arrival recorded.
    assert (owner.display_name, owner.is_owner, owner.is_connected, owner.email) == (
        "owner",
        True,
        False,
        "owner@example.com",
    )
    assert owner.last_seen is not None
    assert (bob.display_name, bob.is_connected, bob.last_input_at) == ("bob", True, "2026-10-22T09:59:50.000000000Z")
    assert (carol.display_name, carol.email, carol.is_connected, carol.last_seen) == (
        "Carol",
        "carol@example.com",
        False,
        None,
    )
    assert (friend.kind, friend.display_name, friend.handle, friend.is_connected) == (
        "invited",
        "friend@example.com",
        "friend",
        False,
    )
    assert (claude.kind, claude.display_name, claude.handle, claude.is_connected) == (
        "visiting_agent",
        "Josh's Claude",
        "Joshs-Claude",
        True,
    )
    assert claude.last_seen == "2026-10-22T09:59:40.000000000Z"
    assert agent.handle == "agent"
    assert {entry.color for entry in document.participants} <= set(PARTICIPANT_COLORS)


def test_an_address_granted_beside_the_person_it_belongs_to_is_not_listed_as_invited(tmp_path: Path) -> None:
    """Imbue Cloud grants a new workspace to its owner's own address, which is no invitation still out."""
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(
        '[workspace]\nusers = ["user-bob-4471"]\nemails = ["Owner@Example.com", "bob@example.com", "friend@example.com"]\n'
    )
    source.presence.heartbeat(_OWNER, _T0)
    source.presence.heartbeat(_BOB, _T0)

    document = source.document(_T0)

    assert _keys(document) == [
        "user:user-owner-9c21",
        "user:user-bob-4471",
        "email:friend@example.com",
        "workspace-agent",
    ]


def test_an_owners_address_is_still_listed_as_invited_until_the_owner_is_known_by_it(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text('[workspace]\nemails = ["owner@example.com"]\n')
    source.presence.heartbeat(_ANONYMOUS_OWNER, _T0)

    assert _keys(source.document(_T0)) == ["owner", "email:owner@example.com", "workspace-agent"]


def test_a_person_a_domain_grant_admitted_is_listed_from_their_presence_while_the_domain_is_granted(
    tmp_path: Path,
) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(_GRANTS)
    source.presence.heartbeat(_OWNER, _T0)
    # Dana came in through the partner.org grant; Eve's domain is not granted.
    source.presence.heartbeat(_DANA, _T0 - timedelta(hours=1), last_input_at=_T0 - timedelta(hours=1))
    source.presence.heartbeat(_EVE, _T0)

    document = source.document(_T0)

    assert _keys(document) == [
        "user:user-owner-9c21",
        "user:user-bob-4471",
        "user:user-carol-1138",
        "user:user-dana-7720",
        "email:friend@example.com",
        "workspace-agent",
    ]
    owner, bob, carol, dana, friend, agent = document.participants
    assert (dana.kind, dana.display_name, dana.email, dana.is_connected, dana.is_admitted_by_domain) == (
        "person",
        "dana",
        "dana@partner.org",
        False,
        True,
    )
    assert dana.last_seen == "2026-10-22T09:00:00.000000000Z"
    assert [entry.is_admitted_by_domain for entry in (owner, bob, carol, friend, agent)] == [False] * 5

    # A domain grant that goes away takes its visitors off the roster, presence files and all.
    source.share_grants.share_grants_path.write_text(
        '[workspace]\nusers = ["user-bob-4471"]\nemails = []\nemail_domains = []\n'
    )
    assert _keys(source.document(_T0)) == ["user:user-owner-9c21", "user:user-bob-4471", "workspace-agent"]


def test_a_granted_account_that_never_arrived_is_named_from_the_desktops_identities(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(_GRANTS)
    source.presence.heartbeat(_ANONYMOUS_OWNER, _T0)

    # With nothing known, a neutral label stands in for the name, never the account's id; two such people are told
    # apart by their handles.
    bob, carol = source.document(_T0).participants[1:3]
    assert (carol.key, carol.display_name, carol.email) == ("user:user-carol-1138", "Guest", None)
    assert (bob.display_name, bob.handle, carol.handle) == ("Guest", "Guest", "Guest-2")

    source.share_identities.share_identities_path.write_text(
        json.dumps(
            {
                "version": 1,
                "identities": {
                    "user-carol-1138": {"email": "carol@partner.org", "display_name": None},
                    "user-bob-4471": {"email": "bob@example.com", "display_name": "Bob B."},
                },
            }
        )
    )
    bob, carol = source.document(_T0).participants[1:3]
    assert (bob.display_name, bob.email, bob.handle) == ("Bob B.", "bob@example.com", "Bob-B.")
    assert (carol.display_name, carol.email, carol.handle) == ("carol", "carol@partner.org", "carol")

    # What presence and the arrival recorded come first: the sidecar is the fallback for someone never seen.
    source.presence.heartbeat(_BOB, _T0)
    bob = source.document(_T0).participants[1]
    assert (bob.display_name, bob.email) == ("Bob B.", "bob@example.com")
    source.users.record_user(
        UserRecord(
            user_id=UserId("user-bob-4471"),
            desktop_id=DesktopId("bob"),
            desktop_name="Bob",
            email="robert@example.com",
            display_name="Robert",
            last_seen=_T0,
        )
    )
    bob = source.document(_T0).participants[1]
    assert (bob.display_name, bob.email) == ("Robert", "bob@example.com")


def test_a_visiting_agent_is_offline_past_the_window_and_a_colliding_name_is_suffixed(tmp_path: Path) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text('[workspace]\nusers = ["user-agent-0001"]\n')
    source.agent_grants.agent_grants_path.write_text(_AGENT_GRANTS.replace("Josh's Claude", "agent"))
    source.agent_last_seen_path.parent.mkdir(parents=True)
    source.agent_last_seen_path.write_text(
        json.dumps({"va-0123456789abcdef0123456789abcdef": (_T0 - PRESENCE_CONNECTED_WINDOW).isoformat()})
    )
    source.presence.heartbeat(RequestIdentity(owner=False, user_id="user-agent-0001", email="agent@example.com"), _T0)

    document = source.document(_T0)

    person, claude = document.participants[1:3]
    # The workspace agent's handle is reserved first, so a person called "agent" is "agent-2" and the visiting agent
    # named the same is "agent-3".
    assert (person.display_name, person.handle) == ("agent", "agent-2")
    assert (claude.handle, claude.is_connected) == ("agent-3", False)
    assert document.participants[-1].handle == "agent"


def test_the_watch_waits_for_a_files_directory_to_appear_then_announces_and_follows_it(tmp_path: Path) -> None:
    grants_path = tmp_path / "agent_access" / "grants.toml"
    announced: list[int] = []
    watch = RosterWatch(
        watched_paths=(grants_path,), announce=lambda: announced.append(1), retry_interval_seconds=0.01
    )
    watch.start()
    try:
        assert watch.pending_paths == (grants_path,)
        grants_path.parent.mkdir()
        grants_path.write_text("[[agents]]\n")
        wait_for(lambda: watch.pending_paths == (), timeout=5.0, poll_interval=0.01, error_message="never watched")
        # The late watch announces once, since the file was written before it began.
        wait_for(lambda: len(announced) >= 1, timeout=5.0, poll_interval=0.01, error_message="never announced")
        seen = len(announced)
        grants_path.write_text("[[agents]]\n# changed\n")
        wait_for(lambda: len(announced) > seen, timeout=5.0, poll_interval=0.01, error_message="the write was missed")
    finally:
        watch.stop()


def test_one_hand_edited_grants_entry_costs_one_roster_entry_and_is_warned_about_once(
    tmp_path: Path, loguru_records: list[str]
) -> None:
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(
        '[workspace]\nusers = ["user-bob-4471", "not/a/user/id"]\nemails = ["friend@example.com", "bob"]\n'
    )

    first = source.document(_T0)
    second = source.document(_T0)

    assert (
        _keys(first) == _keys(second) == ["owner", "user:user-bob-4471", "email:friend@example.com", "workspace-agent"]
    )
    warnings = [record for record in loguru_records if record.startswith("WARNING")]
    assert len(warnings) == 2
    assert any("not/a/user/id" in record for record in warnings)
    assert any("email:bob" in record for record in warnings)

    # The same entry in a rewritten document is warned about again, once.
    source.share_grants.share_grants_path.write_text('[workspace]\nusers = ["not/a/user/id"]\nemails = []\n')
    source.document(_T0)
    source.document(_T0)
    assert len([record for record in loguru_records if record.startswith("WARNING")]) == 3

    # Each document keeps its own record: a refused agent entry (which the agent grants parser admits through no
    # file, so it is handed to the helper) is warned about once beside the share grants' entry, build after build.
    for _ in range(2):
        assert source._key_or_none("agent:not an id", source._agent_grants_document()) is None
        source.document(_T0)
    assert len([record for record in loguru_records if record.startswith("WARNING")]) == 4


def test_the_announcer_pushes_a_roster_once_until_it_changes(tmp_path: Path) -> None:
    source = _source(tmp_path)
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()
    announcer = build_roster_announcer(source, broadcaster, lambda: _T0)
    try:
        announcer.announce()
        announcer.announce()
        (first,) = drain_messages(client_queue)
        assert first["type"] == "roster_updated"
        assert [entry["key"] for entry in first["participants"]] == ["owner", "workspace-agent"]

        # The roster changed (the owner's account heartbeated), so the next announcement goes out; the one after
        # it, of the same document again, does not.
        source.presence.heartbeat(_OWNER, _T0)
        announcer.announce()
        announcer.announce()
        (second,) = drain_messages(client_queue)
        assert [entry["key"] for entry in second["participants"]] == ["user:user-owner-9c21", "workspace-agent"]
    finally:
        broadcaster.unregister(client_queue)


def test_the_announcer_pushes_documents_in_the_order_they_are_computed(tmp_path: Path) -> None:
    """Two announces racing from threads of their own (a heartbeat's and the sweep's) never leave an older document
    as the last one pushed, which the skip of an equal document would then leave standing: the second announce,
    begun while the first is still computing, gets to compute only once the first has pushed the connected roster,
    and pushes the disconnected one (its clock says the owner's heartbeats have stopped) last."""
    source = _source(tmp_path)
    source.presence.heartbeat(_OWNER, _T0)
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()
    clocks = iter((_T0, _T0 + PRESENCE_CONNECTED_WINDOW + timedelta(minutes=1)))
    is_second_started = threading.Event()
    pushed_before_the_second_computed: list[list[dict[str, Any]]] = []

    def owner_connected_in(messages: list[dict[str, Any]]) -> list[bool]:
        return [
            next(entry for entry in message["participants"] if entry["is_owner"])["is_connected"]
            for message in messages
        ]

    def now() -> datetime:
        moment = next(clocks)
        if not is_second_started.is_set():
            is_second_started.set()
            second.start()
        else:
            pushed_before_the_second_computed.append(drain_messages(client_queue))
        return moment

    announcer = build_roster_announcer(source, broadcaster, now)
    second = threading.Thread(target=announcer.announce)
    try:
        announcer.announce()
        second.join(timeout=5.0)
        assert not second.is_alive()
        (first_pushed,) = pushed_before_the_second_computed
        assert owner_connected_in(first_pushed) == [True]
        assert owner_connected_in(drain_messages(client_queue)) == [False]
    finally:
        broadcaster.unregister(client_queue)


def test_the_watch_folds_a_burst_of_file_events_into_one_announcement(tmp_path: Path) -> None:
    announced: list[int] = []
    watch = RosterWatch(watched_paths=(), announce=lambda: announced.append(1), coalesce_seconds=0.05)
    watch.start()
    try:
        # An atomic replace fires twice, and a second write may land within the window: one announcement.
        watch.note_change()
        watch.note_change()
        watch.note_change()
        wait_for(lambda: len(announced) >= 1, timeout=5.0, poll_interval=0.01, error_message="never announced")
        assert announced == [1]
        # A later event, after the window, is its own announcement.
        watch.note_change()
        wait_for(
            lambda: len(announced) >= 2, timeout=5.0, poll_interval=0.01, error_message="the later write was missed"
        )
        assert announced == [1, 1]
    finally:
        watch.stop()


def test_a_persons_picture_is_the_shells_own_route_versioned_by_the_connectors_url(tmp_path: Path) -> None:
    """The roster never names the connector's picture URL (the pages admit no outside image): a person with a
    picture is pointed at the shell's picture route, versioned so a newer picture is a newer URL (4.2)."""
    source = _source(tmp_path)
    source.share_grants.share_grants_path.write_text(_GRANTS)
    share_env_path = tmp_path / "share.env"
    share_env_path.write_text("SHARE_BROKER_URL=https://broker.example\n")

    def connector(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/user-bob-4471/profile":
            return httpx.Response(
                200,
                json={"user_id": "user-bob-4471", "display_name": "Bob", "profile_picture_url": "https://a/bob.png"},
            )
        return httpx.Response(404, json={"detail": "no such user"})

    pictured = source.model_copy_update(
        to_update(
            source.field_ref().profiles,
            ProfileResolver(
                cache_directory=tmp_path / "profiles",
                share_env_path=share_env_path,
                transport=httpx.MockTransport(connector),
            ),
        )
    )
    source.presence.heartbeat(_BOB, _T0)
    refreshed = threading.Event()
    pictured.profiles.add_refresh_listener(refreshed.set)
    pictured.document(_T0)
    assert refreshed.wait(timeout=10)

    bob = next(entry for entry in pictured.document(_T0).participants if str(entry.key) == "user:user-bob-4471")
    assert (
        bob.profile_picture_url
        == f"/api/roster/user:user-bob-4471/picture?v={picture_version_of('https://a/bob.png')}"
    )
    assert bob.display_name == "Bob"
