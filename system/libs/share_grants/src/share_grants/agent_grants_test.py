import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from share_grants.agent_grants import (
    INVITE_LIFETIME,
    WORKSPACE_SCOPE,
    AgentGrant,
    AgentGrantsError,
    AgentInvite,
    AgentScopeError,
    find_grant_by_token,
    find_invite_by_code,
    fingerprint_of_public_key_line,
    hash_admission_token,
    hash_invite_code,
    is_agent_id,
    is_invite_id,
    later_expiry,
    merge_scopes,
    mint_admission_token,
    mint_agent_id,
    mint_invite_code,
    mint_invite_id,
    normalize_invite_code,
    parse_agent_grants,
    parse_agent_invites,
    read_agent_last_seen_times,
    render_agent_grants,
    render_agent_invites,
    sanitize_agent_name,
    validate_scope,
)

# A public key and the fingerprint ``ssh-keygen -lf`` prints for it, so the fingerprint rule here is checked against
# OpenSSH's; every grant these tests make carries this key.
_VECTOR_PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIqI4910CfGV/VLbLTy6XXLKZwm/HZQSG/N0iAG0D29c"
_VECTOR_FINGERPRINT = "SHA256:fe85JkIjo8VPe+XqXJGH5Mau1EMFdK1OdKvJUFicyA8"

_NOW = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)


def make_grant(
    agent_id: str = "", scope: "str | list[str]" = WORKSPACE_SCOPE, expires_at: datetime | None = None
) -> AgentGrant:
    public_key, fingerprint = _VECTOR_PUBLIC_KEY, fingerprint_of_public_key_line(_VECTOR_PUBLIC_KEY)
    return AgentGrant(
        agent_id=agent_id or mint_agent_id(),
        name="Josh's Claude",
        public_key=public_key,
        fingerprint=fingerprint,
        token_sha256=hash_admission_token("token-" + fingerprint),
        scope=scope,
        granter="user:8c0f-owner",
        created_at=_NOW,
        expires_at=expires_at,
    )


def test_sanitize_agent_name_strips_controls_quotes_and_whitespace_and_caps_length() -> None:
    assert sanitize_agent_name('  Josh\'s\u200b  "Claude"\tCode\n ') == "Joshs Claude Code"
    assert sanitize_agent_name("‮Imbue Security") == "Imbue Security"
    assert sanitize_agent_name("x" * 100) == "x" * 60
    assert sanitize_agent_name("\u0000‏") == ""


def test_invite_code_shape_and_normalization() -> None:
    code = mint_invite_code()
    assert len(code) == 14 and code.count("-") == 2
    assert all(character in "0123456789ABCDEFGHJKMNPQRSTVWXYZ-" for character in code)
    assert normalize_invite_code(" 7k3m-qxOa 2pfh ") == "7K3MQX0A2PFH"
    assert normalize_invite_code("1l-ii") == "1111"
    assert hash_invite_code(code.lower()) == hash_invite_code(code.replace("-", ""))


def test_admission_token_is_random_and_hashes_stably() -> None:
    first, second = mint_admission_token(), mint_admission_token()
    assert first != second and len(first) >= 40
    assert hash_admission_token(first) == hash_admission_token(first)
    assert hash_admission_token(first) != hash_admission_token(second)


def test_last_seen_times_read_an_absent_file_quietly_and_warn_about_one_that_cannot_be_read(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "last_seen.json"
    assert read_agent_last_seen_times(path) == {}
    assert caplog.records == []

    path.write_text("not json")
    assert read_agent_last_seen_times(path) == {}
    path.write_text("[]")
    assert read_agent_last_seen_times(path) == {}
    assert [record.levelname for record in caplog.records] == ["WARNING", "WARNING"]

    # An entry whose time cannot be read is left out rather than failing the read, each noted at debug level.
    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="share_grants.agent_grants")
    path.write_text(json.dumps({"va-1": "2026-10-15T18:00:00+00:00", "va-2": "yesterday", "va-3": 3}))
    assert read_agent_last_seen_times(path) == {"va-1": _NOW}
    assert [record.levelname for record in caplog.records] == ["DEBUG", "DEBUG"]
    assert [record.getMessage().split(" at ")[0] for record in caplog.records] == [
        "Skipped the last-seen time of va-2",
        "Skipped the last-seen time of va-3",
    ]


def test_fingerprint_of_public_key_line_matches_openssh() -> None:
    assert fingerprint_of_public_key_line(_VECTOR_PUBLIC_KEY) == _VECTOR_FINGERPRINT


def test_agent_ids_have_the_prefix_and_shape() -> None:
    agent_id = mint_agent_id()
    assert is_agent_id(agent_id)
    assert not is_agent_id("agent-" + "a" * 32)
    assert not is_agent_id("va-short")


def test_validate_scope_accepts_workspace_and_grantable_apps_only() -> None:
    assert validate_scope("workspace", ["chat"]) == WORKSPACE_SCOPE
    assert validate_scope(["files", "chat", "chat"], ["chat", "files"]) == ["chat", "files"]
    with pytest.raises(AgentScopeError):
        validate_scope(["terminal-pty"], ["chat"])
    with pytest.raises(AgentScopeError):
        validate_scope([], ["chat"])
    with pytest.raises(AgentScopeError):
        validate_scope("everything", ["chat"])


def test_grants_render_and_parse_round_trip_including_expiry_and_app_scope() -> None:
    expiring = make_grant(scope=["chat", "files"], expires_at=_NOW + timedelta(days=7))
    grants = [make_grant(), expiring]
    text = render_agent_grants(grants)
    assert "[[agents]]" in text and 'scope = ["chat", "files"]' in text and "expires_at" in text
    assert parse_agent_grants(text) == grants
    assert parse_agent_grants("") == []
    # Control characters a trusted caller may assert, and an emoji a sanitized name keeps, both survive the file.
    odd = make_grant()
    odd.granter = "user:a\rb\x00\x7f"
    odd.name = "Josh's Claude \U0001f600"
    assert parse_agent_grants(render_agent_grants([odd])) == [odd]


def test_parse_agent_grants_fails_closed_on_malformation() -> None:
    with pytest.raises(AgentGrantsError):
        parse_agent_grants("[[agents]]\nagent_id = 'va-nope'\n")
    with pytest.raises(AgentGrantsError):
        parse_agent_grants("agents = 3\n")
    with pytest.raises(AgentGrantsError):
        parse_agent_grants("not toml at all [[")
    duplicated = render_agent_grants([make_grant(agent_id="va-" + "1" * 32), make_grant(agent_id="va-" + "1" * 32)])
    with pytest.raises(AgentGrantsError):
        parse_agent_grants(duplicated)


def test_invites_render_and_parse_round_trip() -> None:
    invite = AgentInvite(
        invite_id=mint_invite_id(),
        code_sha256=hash_invite_code("7K3M-QX9A-2PFH"),
        scope=WORKSPACE_SCOPE,
        granter="agent:va-" + "2" * 32,
        name_hint="Ada's Codex",
        created_at=_NOW,
        expires_at=_NOW + INVITE_LIFETIME,
        failed_attempts=2,
        grant_expires_at=_NOW + timedelta(days=1),
    )
    assert is_invite_id(invite.invite_id) and not is_invite_id(invite.code_sha256)
    assert INVITE_LIFETIME == timedelta(hours=24)
    text = render_agent_invites([invite])
    assert parse_agent_invites(text) == [invite]
    with pytest.raises(AgentGrantsError, match="duplicate invite id"):
        parse_agent_invites(text + "\n" + text)
    assert find_invite_by_code([invite], "7k3mqx9a2pfh") is invite
    assert find_invite_by_code([invite], "7K3M-QX9A-2PFX") is None
    with pytest.raises(AgentGrantsError):
        parse_agent_invites(
            "[[invites]]\ncode_sha256 = 'x'\nscope = 'workspace'\ngranter = 'g'\ncreated_at = 'yesterday'\n"
        )


def test_an_invite_stored_without_an_id_reads_with_a_stable_one_that_is_not_its_code_hash() -> None:
    code_sha256 = hash_invite_code("7K3M-QX9A-2PFH")
    stored = (
        f"[[invites]]\ncode_sha256 = '{code_sha256}'\nscope = 'workspace'\ngranter = 'user:owner'\n"
        "created_at = '2026-10-15T18:00:00Z'\nexpires_at = '2026-10-15T18:15:00Z'\n"
    )
    first, second = parse_agent_invites(stored)[0], parse_agent_invites(stored)[0]
    assert is_invite_id(first.invite_id) and first.invite_id == second.invite_id
    assert code_sha256[:32] not in first.invite_id
    assert parse_agent_invites(render_agent_invites([first])) == [first]
    with pytest.raises(AgentGrantsError, match="not an invite id"):
        parse_agent_invites(stored + "invite_id = 'vi-short'\n")


def test_merging_scopes_never_shrinks_either_side() -> None:
    assert merge_scopes(["chat"], ["files"]) == ["chat", "files"]
    assert merge_scopes(["files", "chat"], ["chat"]) == ["chat", "files"]
    assert merge_scopes(["chat"], WORKSPACE_SCOPE) == WORKSPACE_SCOPE
    assert merge_scopes(WORKSPACE_SCOPE, ["chat"]) == WORKSPACE_SCOPE
    assert merge_scopes(WORKSPACE_SCOPE, WORKSPACE_SCOPE) == WORKSPACE_SCOPE


def test_the_later_expiry_wins_and_no_expiry_beats_any_date() -> None:
    sooner, later = _NOW + timedelta(days=1), _NOW + timedelta(days=9)
    assert later_expiry(sooner, later) == later
    assert later_expiry(later, sooner) == later
    assert later_expiry(None, later) is None
    assert later_expiry(sooner, None) is None
    assert later_expiry(None, None) is None


def test_admits_service_follows_the_scope_and_the_registry() -> None:
    workspace_grant = make_grant()
    assert workspace_grant.admits_service(None, ["chat"])
    assert workspace_grant.admits_service("terminal-pty", ["chat"])
    app_grant = make_grant(scope=["chat"])
    assert app_grant.admits_service("chat", ["chat", "files"])
    assert not app_grant.admits_service("files", ["chat", "files"])
    assert not app_grant.admits_service(None, ["chat"])
    # An app that has since become internal is no longer grantable, so it is no longer admitted.
    assert not app_grant.admits_service("chat", ["files"])


def test_find_grant_by_token_ignores_expired_grants() -> None:
    live = make_grant()
    expired = make_grant(expires_at=_NOW - timedelta(seconds=1))
    assert find_grant_by_token([expired, live], "token-" + live.fingerprint, _NOW) is live
    assert find_grant_by_token([expired], "token-" + expired.fingerprint, _NOW) is None
    assert find_grant_by_token([live], "wrong", _NOW) is None
