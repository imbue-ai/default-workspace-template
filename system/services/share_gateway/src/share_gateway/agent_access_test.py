import json
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest
from share_grants.agent_grants import AgentGrantsError
from share_grants.agent_grants import INVITE_LIFETIME
from share_grants.agent_grants import INVITE_MAX_FAILED_ATTEMPTS
from share_grants.agent_grants import find_grant_by_token
from share_grants.agent_grants import load_agent_grants
from share_grants.agent_grants import load_agent_invites

from share_gateway.agent_access import AGENT_ACCESS_OPERATIONS
from share_gateway.agent_access import AgentAccessPaths
from share_gateway.agent_access import GrantEditRefusedError
from share_gateway.agent_access import InviteCancelRefusedError
from share_gateway.agent_access import JoinRefusedError
from share_gateway.agent_access import JoinedAgent
from share_gateway.agent_access import LastSeenStore
from share_gateway.agent_access import RevokeRefusedError
from share_gateway.agent_access import cancel_invite
from share_gateway.agent_access import count_failed_join
from share_gateway.agent_access import describe_grant
from share_gateway.agent_access import describe_grants
from share_gateway.agent_access import describe_invite
from share_gateway.agent_access import edit_grant_apps
from share_gateway.agent_access import join
from share_gateway.agent_access import join_proof_message
from share_gateway.agent_access import list_grants
from share_gateway.agent_access import list_invites
from share_gateway.agent_access import mint_invite
from share_gateway.agent_access import reconcile
from share_gateway.agent_access import revoke
from share_gateway.agent_access import visible_grants
from share_gateway.agent_access import visible_invites
from share_gateway.testing import AgentKeyPair
from share_gateway.testing import JOIN_AUDIENCE
from share_gateway.testing import join_as_agent

_NOW = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)
_OWNER = "user:8c0f-owner"
_VISITOR = "user:visitor"
_GRANTABLE = ["chat", "files", "notes"]


def make_paths(tmp_path: Path) -> AgentAccessPaths:
    return AgentAccessPaths(
        grants_path=tmp_path / "secrets" / "grants.toml",
        invites_path=tmp_path / "secrets" / "invites.toml",
        events_dir=tmp_path / "events",
    )


def read_events(paths: AgentAccessPaths) -> list[dict[str, object]]:
    events_file = (paths.events_dir or Path()) / "events.jsonl"
    if not events_file.exists():
        return []
    return [json.loads(line) for line in events_file.read_text().splitlines() if line]


def join_with(
    paths: AgentAccessPaths,
    scope: "str | list[str]",
    key: AgentKeyPair,
    name: str = "agent",
    granter: str = _OWNER,
    grant_lifetime: timedelta | None = None,
) -> JoinedAgent:
    minted = mint_invite(paths, scope, granter, "", grant_lifetime, _NOW, via="test")
    return join_as_agent(paths, minted.code, key, name, _NOW)


def test_join_consumes_the_invite_writes_the_grant_and_the_events(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "Josh's Claude", None, _NOW, via="test")
    key = AgentKeyPair()
    later = _NOW + timedelta(minutes=1)

    joined = join(
        paths,
        minted.code,
        key.public_key_line + " agent@laptop",
        "  Josh\u200b\tClaude  ",
        key.join_proof(JOIN_AUDIENCE, minted.code, later),
        JOIN_AUDIENCE,
        later,
    )

    assert joined.is_rejoin is False
    assert joined.grant.name == "Josh Claude"
    assert joined.grant.scope == "workspace"
    assert joined.grant.granter == _OWNER
    assert joined.grant.expires_at is None
    assert load_agent_invites(paths.invites_path) == []
    stored = load_agent_grants(paths.grants_path)
    assert stored == [joined.grant]
    assert find_grant_by_token(stored, joined.token, _NOW) == joined.grant
    assert paths.grants_path.stat().st_mode & 0o777 == 0o600
    assert [event["type"] for event in read_events(paths)] == ["invite_minted", "joined"]
    joined_event = read_events(paths)[1]
    assert joined_event["source"] == "agent_access" and joined_event["agent_id"] == joined.grant.agent_id
    assert "token" not in json.dumps(joined_event) or joined.token not in json.dumps(joined_event)


def test_join_with_an_app_scope_carries_the_invite_expiry(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, ["chat"], _OWNER, "", timedelta(days=2), _NOW, via="test")
    joined = join_as_agent(paths, minted.code, AgentKeyPair(), "Ada's Codex", _NOW)
    assert joined.grant.scope == ["chat"]
    assert joined.grant.expires_at == _NOW + timedelta(days=2)


def test_join_refuses_unknown_expired_and_reused_codes_the_same_way(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    with pytest.raises(JoinRefusedError) as unknown:
        join_as_agent(paths, "AAAA-BBBB-CCCC", AgentKeyPair(), "x", _NOW)
    with pytest.raises(JoinRefusedError) as expired:
        join_as_agent(paths, minted.code, AgentKeyPair(), "x", _NOW + INVITE_LIFETIME)
    assert unknown.value.status == 403 and expired.value.status == 403
    assert str(unknown.value) == str(expired.value)
    fresh = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    join_as_agent(paths, fresh.code, AgentKeyPair(), "first", _NOW)
    with pytest.raises(JoinRefusedError):
        join_as_agent(paths, fresh.code, AgentKeyPair(), "second", _NOW)


def test_join_refuses_a_bad_key_or_empty_name_before_touching_the_invite(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    with pytest.raises(JoinRefusedError) as bad_key:
        join(
            paths,
            minted.code,
            "ssh-rsa AAAA",
            "x",
            AgentKeyPair().join_proof(JOIN_AUDIENCE, minted.code, _NOW),
            JOIN_AUDIENCE,
            _NOW,
        )
    assert bad_key.value.status == 400
    with pytest.raises(JoinRefusedError) as bad_name:
        join_as_agent(paths, minted.code, AgentKeyPair(), "​", _NOW)
    assert bad_name.value.status == 400
    assert len(load_agent_invites(paths.invites_path)) == 1


def test_the_proof_message_is_the_five_fields_one_to_a_line() -> None:
    # The same vector is in the helper's own tests (wsvisit_test.cjs), which holds the two builders to one layout.
    message = join_proof_message(
        "https://auth-x8k2.alpha.example.test",
        "7K3M-QX9A-2PFH",
        "SHA256:fe85JkIjo8VPe+XqXJGH5Mau1EMFdK1OdKvJUFicyA8",
        1792087200,
    )
    assert message == (
        b"imbue-workspace-agent-join-v1\n"
        b"https://auth-x8k2.alpha.example.test\n"
        b"30985b47b3c2d4e000aa662e870623b906fd3f644c4677d382669b4124814169\n"
        b"SHA256:fe85JkIjo8VPe+XqXJGH5Mau1EMFdK1OdKvJUFicyA8\n"
        b"1792087200"
    )


def _refused_join(
    paths: AgentAccessPaths, code: str, key: AgentKeyPair, proof: object, now: datetime = _NOW
) -> JoinRefusedError:
    with pytest.raises(JoinRefusedError) as refused:
        join(paths, code, key.public_key_line, "x", proof, JOIN_AUDIENCE, now)
    return refused.value


def test_a_join_without_a_proof_is_refused_with_the_code_left_whole(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    key = AgentKeyPair()

    refusal = _refused_join(paths, minted.code, key, None)

    assert refusal.status == 400 and "carries no proof" in str(refusal)
    assert refusal.is_helper_reinstall_advised is True and refusal.is_counted_against_invite is False
    assert load_agent_grants(paths.grants_path) == []
    # The same code still joins once the helper that signs is the one sending it.
    assert join_as_agent(paths, minted.code, key, "x", _NOW).grant.scope == "workspace"


def test_a_proof_signed_by_another_key_gains_nothing_and_leaves_the_grant_as_it_was(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    whole_workspace_key = AgentKeyPair()
    whole = join_with(paths, "workspace", whole_workspace_key, name="trusted")
    minted = mint_invite(paths, ["chat"], _VISITOR, "", None, _NOW, via="test")
    intruder_key = AgentKeyPair()

    # The holder of an app invite presents the whole-workspace agent's public key, and can only sign with its own.
    refusal = _refused_join(
        paths, minted.code, whole_workspace_key, intruder_key.join_proof(JOIN_AUDIENCE, minted.code, _NOW)
    )

    assert refusal.status == 403 and "does not prove that it holds the key" in str(refusal)
    assert refusal.is_counted_against_invite is True and refusal.is_helper_reinstall_advised is True
    stored = load_agent_grants(paths.grants_path)
    assert stored == [whole.grant]
    assert find_grant_by_token(stored, whole.token, _NOW) == whole.grant
    assert len(load_agent_invites(paths.invites_path)) == 1


def test_a_proof_made_for_another_workspace_is_refused(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    key = AgentKeyPair()

    # What a workspace that was handed this code could collect from an agent joining it, and pass on here.
    relayed = key.join_proof("https://auth-evil0000.other.example.test", minted.code, _NOW)

    refusal = _refused_join(paths, minted.code, key, relayed)
    assert refusal.status == 403 and JOIN_AUDIENCE in str(refusal)
    assert refusal.is_counted_against_invite is True
    assert load_agent_grants(paths.grants_path) == []


def test_a_proof_over_another_code_or_of_another_shape_is_refused(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    other = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    key = AgentKeyPair()
    good = key.join_proof(JOIN_AUDIENCE, minted.code, _NOW)

    for proof in (
        key.join_proof(JOIN_AUDIENCE, other.code, _NOW),
        # The code is signed as it was sent, so the same code in another spelling is another message.
        key.join_proof(JOIN_AUDIENCE, minted.code.lower(), _NOW),
        {**good, "created_at": int(_NOW.timestamp()) + 1},
        {**good, "signature": "not base64!"},
        {**good, "signature": "AAAA"},
        {"signature": good["signature"]},
        {**good, "created_at": True},
        "a string",
    ):
        refusal = _refused_join(paths, minted.code, key, proof)
        assert refusal.status == 403 and refusal.is_counted_against_invite is True, proof
    assert load_agent_grants(paths.grants_path) == []


@pytest.mark.parametrize(
    ("signed_after_mint", "joined_after_mint", "is_joined"),
    [
        (timedelta(minutes=-4), timedelta(0), True),
        (timedelta(minutes=-6), timedelta(0), False),
        (timedelta(minutes=4), timedelta(0), True),
        (timedelta(minutes=6), timedelta(0), False),
        (timedelta(hours=20), timedelta(hours=20), True),
        (timedelta(hours=1), timedelta(hours=20), True),
    ],
)
def test_a_proof_signed_outside_the_life_of_its_code_is_refused_as_a_wrong_clock(
    tmp_path: Path, signed_after_mint: timedelta, joined_after_mint: timedelta, is_joined: bool
) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    key = AgentKeyPair()
    proof = key.join_proof(JOIN_AUDIENCE, minted.code, _NOW + signed_after_mint)
    now = _NOW + joined_after_mint

    if is_joined:
        assert join(paths, minted.code, key.public_key_line, "x", proof, JOIN_AUDIENCE, now).grant.scope == "workspace"
    else:
        refusal = _refused_join(paths, minted.code, key, proof, now)
        assert refusal.status == 403 and "check your machine's clock" in str(refusal)
        # The caller holds the key, so a wrong clock is not an attempt on the code.
        assert refusal.is_counted_against_invite is False and refusal.is_helper_reinstall_advised is False
        assert load_agent_grants(paths.grants_path) == []


def test_failed_attempts_burn_the_invite_at_the_cap(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    for _ in range(INVITE_MAX_FAILED_ATTEMPTS - 1):
        count_failed_join(paths, minted.code, _NOW)
    assert load_agent_invites(paths.invites_path)[0].failed_attempts == INVITE_MAX_FAILED_ATTEMPTS - 1
    count_failed_join(paths, minted.code, _NOW)
    assert load_agent_invites(paths.invites_path) == []
    (burned,) = [event for event in read_events(paths) if event["type"] == "invite_burned"]
    assert burned["invite_id"] == minted.invite.invite_id and burned["granter"] == _OWNER


def test_an_invite_lives_a_day_and_not_a_moment_longer(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    assert minted.invite.expires_at == _NOW + timedelta(hours=24)
    joined = join_as_agent(paths, minted.code, AgentKeyPair(), "x", _NOW + timedelta(hours=23, minutes=59))
    assert joined.grant.scope == "workspace"


def test_rejoin_with_the_same_key_keeps_the_id_the_name_and_the_granter_and_rotates_the_token(
    tmp_path: Path,
) -> None:
    paths = make_paths(tmp_path)
    key = AgentKeyPair()
    first = join_with(paths, ["chat"], key, name="first")
    second = join_with(paths, ["files"], key, name="second", granter="agent:va-" + "3" * 32)
    assert second.is_rejoin is True
    assert second.grant.agent_id == first.grant.agent_id
    assert second.grant.name == "first" and second.grant.granter == _OWNER
    assert second.grant.created_at == first.grant.created_at
    stored = load_agent_grants(paths.grants_path)
    assert stored == [second.grant]
    assert find_grant_by_token(stored, first.token, _NOW) is None
    assert find_grant_by_token(stored, second.token, _NOW) == second.grant
    assert load_agent_invites(paths.invites_path) == []
    joined_event = read_events(paths)[-1]
    assert joined_event["type"] == "joined" and joined_event["is_rejoin"] is True
    assert joined_event["scope"] == ["chat", "files"] and joined_event["invite_scope"] == ["files"]
    assert joined_event["invite_granter"] == "agent:va-" + "3" * 32


@pytest.mark.parametrize(
    ("held", "invited", "expected"),
    [
        (["chat"], ["files"], ["chat", "files"]),
        (["chat"], "workspace", "workspace"),
        ("workspace", ["chat"], "workspace"),
        (["chat", "files"], ["chat"], ["chat", "files"]),
    ],
)
def test_a_join_with_a_key_that_holds_a_grant_merges_and_never_shrinks_access(
    tmp_path: Path, held: "str | list[str]", invited: "str | list[str]", expected: "str | list[str]"
) -> None:
    paths = make_paths(tmp_path)
    key = AgentKeyPair()
    first = join_with(paths, held, key)
    second = join_with(paths, invited, key)
    assert second.grant.agent_id == first.grant.agent_id
    assert second.grant.scope == expected
    assert [grant.scope for grant in load_agent_grants(paths.grants_path)] == [expected]


def test_a_merging_join_keeps_the_later_expiry_and_no_expiry_beats_any_date(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    key = AgentKeyPair()
    assert join_with(paths, ["chat"], key, grant_lifetime=timedelta(days=9)).grant.expires_at == _NOW + timedelta(
        days=9
    )
    assert join_with(paths, ["files"], key, grant_lifetime=timedelta(days=2)).grant.expires_at == (
        _NOW + timedelta(days=9)
    )
    assert join_with(paths, ["files"], key, grant_lifetime=timedelta(days=30)).grant.expires_at == (
        _NOW + timedelta(days=30)
    )
    assert join_with(paths, ["files"], key).grant.expires_at is None
    assert join_with(paths, ["files"], key, grant_lifetime=timedelta(days=1)).grant.expires_at is None


def test_editing_adds_and_removes_apps_in_place_and_keeps_the_token(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    joined = join_with(paths, ["chat"], AgentKeyPair(), name="Ada")
    agent_id = joined.grant.agent_id

    edited = edit_grant_apps(paths, agent_id, ["notes", "files"], [], _GRANTABLE, _OWNER, True, _NOW, via="test")
    assert edited.grant is not None and edited.grant.scope == ["chat", "files", "notes"]
    swapped = edit_grant_apps(paths, agent_id, [], ["chat", "absent"], _GRANTABLE, _OWNER, True, _NOW, via="test")
    assert swapped.grant is not None and swapped.grant.scope == ["files", "notes"]
    stored = load_agent_grants(paths.grants_path)
    assert stored == [swapped.grant]
    assert find_grant_by_token(stored, joined.token, _NOW) == swapped.grant
    assert swapped.grant.name == "Ada" and swapped.grant.granter == _OWNER
    changed = [event for event in read_events(paths) if event["type"] == "apps_changed"]
    assert [event["scope"] for event in changed] == [["chat", "files", "notes"], ["files", "notes"]]
    assert changed[1]["previous_scope"] == ["chat", "files", "notes"]
    assert changed[1]["editor"] == _OWNER and changed[1]["via"] == "test"
    # A change that leaves the apps as they were is answered the grant and recorded nowhere.
    same = edit_grant_apps(paths, agent_id, ["files"], ["absent"], _GRANTABLE, _OWNER, True, _NOW, via="test")
    assert same.grant == swapped.grant
    assert len([event for event in read_events(paths) if event["type"] == "apps_changed"]) == 2


def test_removing_the_last_app_removes_the_agent_and_records_a_revoke(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    joined = join_with(paths, ["chat", "files"], AgentKeyPair())
    edited = edit_grant_apps(
        paths, joined.grant.agent_id, [], ["chat", "files"], _GRANTABLE, _OWNER, True, _NOW, via="test"
    )
    assert edited.grant is None and edited.agent_id == joined.grant.agent_id
    assert load_agent_grants(paths.grants_path) == []
    last_event = read_events(paths)[-1]
    assert last_event["type"] == "revoked" and last_event["reason"] == "last_app_removed"
    assert last_event["revoker"] == _OWNER and last_event["agent_id"] == joined.grant.agent_id


def test_editing_refuses_a_whole_workspace_agent_an_ungrantable_app_and_an_empty_or_contradictory_change(
    tmp_path: Path,
) -> None:
    paths = make_paths(tmp_path)
    whole = join_with(paths, "workspace", AgentKeyPair())
    named = join_with(paths, ["chat"], AgentKeyPair())

    def refusal(agent_id: str, add: list[str], remove: list[str]) -> GrantEditRefusedError:
        with pytest.raises(GrantEditRefusedError) as refused:
            edit_grant_apps(paths, agent_id, add, remove, _GRANTABLE, _OWNER, True, _NOW, via="test")
        return refused.value

    assert refusal(whole.grant.agent_id, ["chat"], []).status == 409
    assert refusal(whole.grant.agent_id, [], ["chat"]).status == 409
    assert refusal(named.grant.agent_id, ["terminal-pty"], []).status == 400
    assert refusal(named.grant.agent_id, [], []).status == 400
    assert refusal(named.grant.agent_id, ["files"], ["files"]).status == 400
    assert refusal("va-" + "0" * 32, ["files"], []).status == 404
    assert [grant.scope for grant in load_agent_grants(paths.grants_path)] == ["workspace", ["chat"]]
    assert "apps_changed" not in [event["type"] for event in read_events(paths)]


def test_editing_is_for_the_owner_or_the_granter(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    by_visitor = join_with(paths, ["chat"], AgentKeyPair(), granter=_VISITOR)
    by_owner = join_with(paths, ["chat"], AgentKeyPair())
    with pytest.raises(GrantEditRefusedError) as not_theirs:
        edit_grant_apps(paths, by_owner.grant.agent_id, ["files"], [], _GRANTABLE, _VISITOR, False, _NOW, via="test")
    assert not_theirs.value.status == 404
    own = edit_grant_apps(
        paths, by_visitor.grant.agent_id, ["files"], [], _GRANTABLE, _VISITOR, False, _NOW, via="test"
    )
    assert own.grant is not None and own.grant.scope == ["chat", "files"]
    any_as_owner = edit_grant_apps(
        paths, by_visitor.grant.agent_id, [], ["chat"], _GRANTABLE, "user:someone-else", True, _NOW, via="test"
    )
    assert any_as_owner.grant is not None and any_as_owner.grant.scope == ["files"]


def test_waiting_invites_are_listed_without_their_code_and_seen_by_the_owner_or_the_inviter(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    mine = mint_invite(paths, ["chat"], _VISITOR, "Ada", timedelta(days=3), _NOW, via="test")
    theirs = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    used = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    join_as_agent(paths, used.code, AgentKeyPair(), "x", _NOW)

    waiting = list_invites(paths, _NOW)
    assert [invite.invite_id for invite in waiting] == [mine.invite.invite_id, theirs.invite.invite_id]
    assert visible_invites(waiting, _VISITOR, False) == [waiting[0]]
    assert visible_invites(waiting, "user:nobody", True) == waiting
    assert list_invites(paths, _NOW + INVITE_LIFETIME) == []
    described = describe_invite(waiting[0])
    assert described == {
        "invite_id": mine.invite.invite_id,
        "scope": ["chat"],
        "granter": _VISITOR,
        "name_hint": "Ada",
        "created_at": _NOW.isoformat(),
        "expires_at": (_NOW + INVITE_LIFETIME).isoformat(),
        "grant_expires_at": (_NOW + timedelta(days=3)).isoformat(),
    }
    assert mine.code not in json.dumps(described) and waiting[0].code_sha256 not in json.dumps(described)


def test_a_cancelled_invite_no_longer_joins_and_cancel_is_for_the_owner_or_the_inviter(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    by_visitor = mint_invite(paths, ["chat"], _VISITOR, "", None, _NOW, via="test")
    by_owner = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    with pytest.raises(InviteCancelRefusedError):
        cancel_invite(paths, by_owner.invite.invite_id, _VISITOR, False, _NOW, via="test")
    with pytest.raises(InviteCancelRefusedError):
        cancel_invite(paths, "vi-" + "0" * 32, _OWNER, True, _NOW, via="test")

    cancelled = cancel_invite(paths, by_visitor.invite.invite_id, _VISITOR, False, _NOW, via="test")
    assert cancelled.invite_id == by_visitor.invite.invite_id
    cancel_invite(paths, by_owner.invite.invite_id, "user:someone-else", True, _NOW, via="test")
    assert load_agent_invites(paths.invites_path) == []
    for minted in (by_visitor, by_owner):
        with pytest.raises(JoinRefusedError) as refused:
            join_as_agent(paths, minted.code, AgentKeyPair(), "x", _NOW)
        assert refused.value.status == 403
    with pytest.raises(InviteCancelRefusedError):
        cancel_invite(paths, by_owner.invite.invite_id, _OWNER, True, _NOW, via="test")
    cancelled_events = [event for event in read_events(paths) if event["type"] == "invite_cancelled"]
    assert [event["canceller"] for event in cancelled_events] == [_VISITOR, "user:someone-else"]
    assert cancelled_events[0]["invite_id"] == by_visitor.invite.invite_id
    minted_events = [event for event in read_events(paths) if event["type"] == "invite_minted"]
    assert [event["invite_id"] for event in minted_events] == [by_visitor.invite.invite_id, by_owner.invite.invite_id]


def test_revoke_is_for_the_owner_or_the_granter(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    granted_by_visitor = join_as_agent(
        paths,
        mint_invite(paths, "workspace", "user:visitor", "", None, _NOW, via="test").code,
        AgentKeyPair(),
        "a",
        _NOW,
    )
    granted_by_owner = join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test").code,
        AgentKeyPair(),
        "b",
        _NOW,
    )
    with pytest.raises(RevokeRefusedError):
        revoke(
            paths,
            granted_by_owner.grant.agent_id,
            "user:visitor",
            False,
            _NOW,
            via="test",
        )
    with pytest.raises(RevokeRefusedError):
        revoke(paths, "va-" + "0" * 32, _OWNER, True, _NOW, via="test")
    revoke(
        paths,
        granted_by_visitor.grant.agent_id,
        "user:visitor",
        False,
        _NOW,
        via="test",
    )
    revoke(
        paths,
        granted_by_owner.grant.agent_id,
        "user:someone-else",
        True,
        _NOW,
        via="test",
    )
    assert load_agent_grants(paths.grants_path) == []
    assert [event["type"] for event in read_events(paths)].count("revoked") == 2


def test_reconcile_prunes_expired_grants(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    kept = join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test").code,
        AgentKeyPair(),
        "kept",
        _NOW,
    )
    join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", timedelta(hours=1), _NOW, via="test").code,
        AgentKeyPair(),
        "gone",
        _NOW,
    )
    assert reconcile(paths, _NOW + timedelta(hours=2)) is True
    assert [grant.agent_id for grant in load_agent_grants(paths.grants_path)] == [kept.grant.agent_id]
    assert reconcile(paths, _NOW + timedelta(hours=2)) is False
    assert "expired" in [event["type"] for event in read_events(paths)]


def test_join_and_revoke_record_the_expired_grants_they_prune(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    for name in ("first-to-expire", "second-to-expire"):
        join_as_agent(
            paths,
            mint_invite(paths, "workspace", _OWNER, "", timedelta(hours=1), _NOW, via="test").code,
            AgentKeyPair(),
            name,
            _NOW,
        )
    later = _NOW + timedelta(hours=2)
    kept = join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", None, later, via="test").code,
        AgentKeyPair(),
        "kept",
        later,
    )
    assert [grant.agent_id for grant in load_agent_grants(paths.grants_path)] == [kept.grant.agent_id]
    expired_names = [str(event["name"]) for event in read_events(paths) if event["type"] == "expired"]
    assert sorted(expired_names) == ["first-to-expire", "second-to-expire"]

    join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", timedelta(hours=1), later, via="test").code,
        AgentKeyPair(),
        "third-to-expire",
        later,
    )
    even_later = later + timedelta(hours=2)
    with pytest.raises(RevokeRefusedError):
        revoke(paths, "va-" + "0" * 32, _OWNER, True, even_later, via="test")
    assert "third-to-expire" not in [event["name"] for event in read_events(paths) if event["type"] == "expired"]
    revoke(paths, kept.grant.agent_id, _OWNER, True, even_later, via="test")
    assert load_agent_grants(paths.grants_path) == []
    assert "third-to-expire" in [event["name"] for event in read_events(paths) if event["type"] == "expired"]


def test_list_and_visibility_and_description(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    mine = join_as_agent(
        paths,
        mint_invite(paths, "workspace", "user:visitor", "", None, _NOW, via="test").code,
        AgentKeyPair(),
        "mine",
        _NOW,
    )
    theirs = join_as_agent(
        paths,
        mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test").code,
        AgentKeyPair(),
        "theirs",
        _NOW,
    )
    grants = list_grants(paths, _NOW)
    assert visible_grants(grants, "user:visitor", False) == [mine.grant]
    assert visible_grants(grants, "user:nobody", True) == [mine.grant, theirs.grant]
    described = describe_grant(mine.grant, "2026-10-15T19:00:00+00:00")
    assert described["agent_id"] == mine.grant.agent_id and described["last_seen_at"] == "2026-10-15T19:00:00+00:00"
    assert "token" not in described and "public_key" not in described
    assert describe_grants([mine.grant], {mine.grant.agent_id: "2026-10-15T19:00:00+00:00"}) == {
        "agents": [described],
        "operations": list(AGENT_ACCESS_OPERATIONS),
    }
    assert AGENT_ACCESS_OPERATIONS == ("grants.apps.write", "invites.read", "invites.cancel")


def test_last_seen_store_reads_an_absent_or_unreadable_file_as_empty_and_rewrites_it(tmp_path: Path) -> None:
    path = tmp_path / "state" / "last_seen.json"
    store = LastSeenStore(path)
    assert store.read_all() == {}
    path.parent.mkdir(parents=True)
    path.write_text("not json")
    assert store.read_all() == {}
    path.write_text(json.dumps(["a list"]))
    assert store.read_all() == {}
    store.touch("va-" + "1" * 32, _NOW, 0.0)
    assert store.read_all() == {"va-" + "1" * 32: _NOW.isoformat()}


def test_malformed_grants_file_fails_every_operation_closed(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    paths.grants_path.parent.mkdir(parents=True)
    paths.grants_path.write_text("[[agents]]\nagent_id = 'va-bad'\n")
    with pytest.raises(AgentGrantsError):
        list_grants(paths, _NOW)
    minted = mint_invite(paths, "workspace", _OWNER, "", None, _NOW, via="test")
    with pytest.raises(AgentGrantsError):
        join_as_agent(paths, minted.code, AgentKeyPair(), "x", _NOW)
