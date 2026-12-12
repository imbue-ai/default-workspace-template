import os
import stat
import threading
from pathlib import Path

import pytest

from share_grants import grants as grants_module
from share_grants.grants import (
    LINK_ONLY_EMAIL_DOMAIN,
    LINK_SHARING_EXCLUDING_FLAGS,
    GrantList,
    Grants,
    GrantsError,
    grants_lock_path,
    is_link_shareable_app,
    load_grants,
    locked_grants_file,
    parse_grants,
    render_grants,
    set_link_only_in_file,
    upgrade_invites,
    upgrade_invites_in_file,
    write_text_atomic,
)

_FULL_GRANTS = """
[workspace]
users = ["user-erin-0001"]
emails = ["Bob@Example.com"]
email_domains = ["imbue.com"]

[services.web]
users = []
emails = ["carol@example.com"]
email_domains = ["partner.org"]
"""

# Documents written before ``users`` existed carry only the two email lists.
_LEGACY_GRANTS = """
[workspace]
emails = ["bob@example.com"]
email_domains = []
"""

_NOBODY = "user-nobody-0000"
# The registered services a per-service grant may admit to.
_GRANTABLE = frozenset({"web", "terminal"})
# The grantable services the gateway lets a link open (not internal, system or critical).
_LINK_SHAREABLE = frozenset({"web"})


def test_workspace_grant_admits_every_service_and_the_shell() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert (
        grants.allows(_NOBODY, "bob@example.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(_NOBODY, "bob@example.com", "web", _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(
            _NOBODY, "bob@example.com", "terminal", _GRANTABLE, _LINK_SHAREABLE
        )
        is True
    )


def test_user_id_grant_matches_regardless_of_email() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert (
        grants.allows(
            "user-erin-0001", "renamed@elsewhere.dev", None, _GRANTABLE, _LINK_SHAREABLE
        )
        is True
    )
    assert (
        grants.allows(
            "user-erin-0001",
            "renamed@elsewhere.dev",
            "terminal",
            _GRANTABLE,
            _LINK_SHAREABLE,
        )
        is True
    )
    assert (
        grants.allows(
            "user-other-0002",
            "renamed@elsewhere.dev",
            None,
            _GRANTABLE,
            _LINK_SHAREABLE,
        )
        is False
    )


def test_workspace_email_domain_grant_matches_by_domain() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert (
        grants.allows(_NOBODY, "anyone@imbue.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(
            _NOBODY, "anyone@not-imbue.com", None, _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(_NOBODY, "imbue.com", None, _GRANTABLE, _LINK_SHAREABLE) is False
    )


def test_allows_email_domain_matches_by_domain_alone() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert grants.workspace.allows_email_domain("Anyone@IMBUE.com") is True
    assert grants.workspace.allows_email_domain("bob@example.com") is False
    assert grants.workspace.allows_email_domain("imbue.com") is False
    assert grants.services["web"].allows_email_domain("dave@partner.org") is True


def test_per_service_grant_admits_only_that_service() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert (
        grants.allows(_NOBODY, "carol@example.com", "web", _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(_NOBODY, "carol@example.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is False
    )
    assert (
        grants.allows(
            _NOBODY, "carol@example.com", "terminal", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(_NOBODY, "dave@partner.org", "web", _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(
            _NOBODY, "dave@partner.org", "terminal", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )


def test_a_per_service_grant_on_a_service_that_is_not_grantable_admits_nobody() -> None:
    grants = parse_grants(_FULL_GRANTS)
    grantable_without_web = frozenset({"terminal"})
    assert (
        grants.allows(
            _NOBODY, "carol@example.com", "web", grantable_without_web, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows_any(_NOBODY, "carol@example.com", grantable_without_web) is False
    )
    # A workspace-level grant still reaches it.
    assert (
        grants.allows(
            _NOBODY, "bob@example.com", "web", grantable_without_web, _LINK_SHAREABLE
        )
        is True
    )


def test_grant_matching_is_case_insensitive() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert (
        grants.allows(_NOBODY, "BOB@EXAMPLE.COM", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(_NOBODY, "Anyone@IMBUE.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )


def test_allows_any_covers_workspace_and_service_grants() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert grants.allows_any(_NOBODY, "bob@example.com", _GRANTABLE) is True
    assert grants.allows_any(_NOBODY, "carol@example.com", _GRANTABLE) is True
    assert (
        grants.allows_any("user-erin-0001", "stranger@nowhere.dev", _GRANTABLE) is True
    )
    assert grants.allows_any(_NOBODY, "stranger@nowhere.dev", _GRANTABLE) is False


def test_a_document_without_users_lists_still_parses() -> None:
    grants = parse_grants(_LEGACY_GRANTS)
    assert (
        grants.allows(_NOBODY, "bob@example.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert grants.workspace.users == set()


def test_empty_grants_admit_nobody() -> None:
    grants = parse_grants("")
    assert (
        grants.allows(_NOBODY, "anyone@example.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is False
    )
    assert grants.allows_any(_NOBODY, "anyone@example.com", _GRANTABLE) is False


def test_has_email_invite_is_exact_and_ignores_domain_grants() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert grants.has_email_invite("bob@example.com") is True
    assert grants.has_email_invite("CAROL@example.com") is True
    assert grants.has_email_invite("anyone@imbue.com") is False
    assert grants.has_email_invite("erin@example.com") is False


# The document as the minds desktop renders it: every scope carries all three lists.
_GRANTS_WITH_A_PER_APP_GRANT = """\
[workspace]
users = ["3f1c"]
emails = []
email_domains = []

[services.docs]
users = []
emails = ["reviewer@example.com"]
email_domains = []

[services.notes]
users = []
emails = []
email_domains = []
"""


def test_granted_app_names_are_the_apps_whose_table_names_anyone() -> None:
    assert parse_grants(_GRANTS_WITH_A_PER_APP_GRANT).granted_app_names() == {"docs"}


@pytest.mark.parametrize(
    "grants_text",
    [
        "",
        '[workspace]\nusers = ["3f1c"]\nemails = ["friend@example.com"]\nemail_domains = ["example.org"]\n',
        '[services.docs]\nusers = ["  ", ""]\n',
        '[services."my-app"]\n',
    ],
)
def test_no_app_is_granted_by_a_workspace_grant_alone_or_an_empty_table(
    grants_text: str,
) -> None:
    assert parse_grants(grants_text).granted_app_names() == set()


def test_a_quoted_table_key_and_each_of_the_three_lists_grant_their_app() -> None:
    text = '[services."my-app"]\nemail_domains = ["example.org"]\n\n[services.other]\nusers = ["3f1c"]\n'
    assert parse_grants(text).granted_app_names() == {"my-app", "other"}


def test_render_grants_roundtrips_through_parse() -> None:
    rendered = render_grants(parse_grants(_FULL_GRANTS))
    reparsed = parse_grants(rendered)
    assert reparsed.workspace.users == {"user-erin-0001"}
    assert reparsed.workspace.emails == {"bob@example.com"}
    assert reparsed.workspace.email_domains == {"imbue.com"}
    assert reparsed.services["web"].emails == {"carol@example.com"}
    assert reparsed.services["web"].email_domains == {"partner.org"}
    assert rendered == render_grants(reparsed)


def test_render_grants_quotes_awkward_service_names_and_values() -> None:
    grants = parse_grants('[services."my app"]\nemails = ["a\\"b@example.com"]\n')
    reparsed = parse_grants(render_grants(grants))
    assert reparsed.services["my app"].emails == {'a"b@example.com'}


@pytest.mark.parametrize(
    "service_name",
    [
        "web",
        "my_app-2",
        "café",
        "²",
        "ｗｅｂ",
        "a.b",
        'a"b',
        "a\\b",
        "two\nlines",
        "x\x7fy",
        "",
    ],
)
def test_render_grants_writes_a_document_that_parses_whatever_a_service_is_named(
    service_name: str,
) -> None:
    grants = Grants(
        workspace=GrantList(["user-erin-0001"], [], []),
        services={service_name: GrantList(["u"], [], [])},
    )

    reparsed = parse_grants(render_grants(grants))

    assert list(reparsed.services) == [service_name]
    assert reparsed.services[service_name].users == {"u"}
    assert reparsed.workspace.users == {"user-erin-0001"}


def test_upgrade_invites_moves_the_email_to_a_user_grant_in_every_scope() -> None:
    grants = parse_grants(
        '[workspace]\nemails = ["bob@example.com"]\n[services.web]\nemails = ["Bob@Example.com", "carol@example.com"]\n'
    )
    upgraded = upgrade_invites(grants, "BOB@example.com", "user-bob-4471")
    assert upgraded is not None
    assert upgraded.workspace.users == {"user-bob-4471"}
    assert upgraded.workspace.emails == set()
    assert upgraded.services["web"].users == {"user-bob-4471"}
    assert upgraded.services["web"].emails == {"carol@example.com"}


def test_upgrade_invites_is_none_when_the_email_is_not_invited() -> None:
    grants = parse_grants(_FULL_GRANTS)
    assert upgrade_invites(grants, "anyone@imbue.com", "user-anyone-1") is None
    assert upgrade_invites(grants, "stranger@nowhere.dev", "user-stranger-1") is None


def test_upgrade_invites_in_file_rewrites_atomically_under_the_lock(
    tmp_path: Path,
) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(_FULL_GRANTS)

    assert (
        upgrade_invites_in_file(grants_path, "bob@example.com", "user-bob-4471") is True
    )

    reparsed = load_grants(grants_path)
    assert reparsed.workspace.users == {"user-bob-4471", "user-erin-0001"}
    assert reparsed.workspace.emails == set()
    assert reparsed.services["web"].emails == {"carol@example.com"}
    assert grants_lock_path(grants_path).exists()
    # No temp file survives the rename.
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [
        "share_grants.toml",
        "share_grants.toml.lock",
    ]
    assert (
        upgrade_invites_in_file(grants_path, "bob@example.com", "user-bob-4471")
        is False
    )


def test_upgrade_invites_in_file_waits_for_a_concurrent_writer(tmp_path: Path) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(
        '[workspace]\nemails = ["bob@example.com", "carol@example.com"]\n'
    )
    holder_ready = threading.Event()
    release_holder = threading.Event()
    upgrade_finished = threading.Event()

    def hold_lock_and_rewrite() -> None:
        with locked_grants_file(grants_path):
            holder_ready.set()
            release_holder.wait(timeout=10)
            grants_path.write_text('[workspace]\nemails = ["bob@example.com"]\n')

    def upgrade() -> None:
        upgrade_invites_in_file(grants_path, "bob@example.com", "user-bob-4471")
        upgrade_finished.set()

    holder = threading.Thread(target=hold_lock_and_rewrite)
    upgrader = threading.Thread(target=upgrade)
    holder.start()
    assert holder_ready.wait(timeout=10)
    upgrader.start()
    # The upgrade cannot land while the other writer holds the lock ...
    assert upgrade_finished.wait(timeout=0.5) is False
    release_holder.set()
    holder.join(timeout=10)
    upgrader.join(timeout=10)
    assert upgrade_finished.is_set()
    # ... and when it does, it sees the writer's document, not the one it was called against.
    reparsed = load_grants(grants_path)
    assert reparsed.workspace.users == {"user-bob-4471"}
    assert reparsed.workspace.emails == set()


def test_upgrade_invites_in_file_raises_when_the_file_is_missing(
    tmp_path: Path,
) -> None:
    with pytest.raises(GrantsError):
        upgrade_invites_in_file(
            tmp_path / "absent.toml", "bob@example.com", "user-bob-4471"
        )


@pytest.mark.parametrize(
    "text",
    [
        "not toml [[",
        "[workspace]\nemails = 'not-a-list'",
        "[workspace]\nemails = [1, 2]",
        "[workspace]\nusers = 'not-a-list'",
        "[workspace]\nemail_domains = 3",
        "workspace = 'not-a-table'",
        "[services]\nweb = 'not-a-table'",
    ],
)
def test_malformed_grants_raise(text: str) -> None:
    with pytest.raises(GrantsError):
        parse_grants(text)


def test_load_grants_fails_closed_when_file_missing(tmp_path: Path) -> None:
    with pytest.raises(GrantsError):
        load_grants(tmp_path / "absent.toml")


def test_load_grants_reads_file(tmp_path: Path) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(_FULL_GRANTS)
    grants = load_grants(grants_path)
    assert (
        grants.allows(_NOBODY, "bob@example.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )


# Link-only sharing: ``email_domains = ["*"]`` on one app's table.

_LINK_GRANTS = """\
[workspace]
users = ["user-erin-0001"]
emails = []
email_domains = []

[services.web]
users = []
emails = []
email_domains = ["*"]

[services.terminal]
users = []
emails = []
email_domains = ["*"]
"""


def test_a_link_only_wildcard_admits_any_email_to_a_link_shareable_app_and_nothing_else() -> (
    None
):
    grants = parse_grants(_LINK_GRANTS)
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "web", _GRANTABLE, _LINK_SHAREABLE
        )
        is True
    )
    # Not the shell, not the auth origin, not a sibling app.
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", None, _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(
            _NOBODY,
            "stranger@nowhere.dev",
            "system_interface",
            _GRANTABLE,
            _LINK_SHAREABLE,
        )
        is False
    )
    assert (
        grants.allows(
            _NOBODY,
            "stranger@nowhere.dev",
            "other",
            _GRANTABLE | {"other"},
            _LINK_SHAREABLE,
        )
        is False
    )


def test_a_link_only_wildcard_on_a_grantable_app_that_is_not_link_shareable_admits_nobody() -> (
    None
):
    grants = parse_grants(_LINK_GRANTS)
    # ``terminal`` is grantable (a named person may be given it) but never opened by a link.
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "terminal", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "terminal", _GRANTABLE, frozenset()
        )
        is False
    )


def test_a_link_only_wildcard_on_an_app_that_is_not_grantable_admits_nobody() -> None:
    grants = parse_grants(_LINK_GRANTS)
    # Link-shareable alone is not enough: the app must also be grantable.
    assert (
        grants.allows(
            _NOBODY,
            "stranger@nowhere.dev",
            "web",
            frozenset({"terminal"}),
            _LINK_SHAREABLE,
        )
        is False
    )


@pytest.mark.parametrize("email", ["", "   "])
def test_a_link_only_wildcard_refuses_an_empty_email(email: str) -> None:
    grants = parse_grants(_LINK_GRANTS)
    assert grants.allows(_NOBODY, email, "web", _GRANTABLE, _LINK_SHAREABLE) is False


def test_a_link_only_wildcard_does_not_disturb_named_grants_on_the_same_app() -> None:
    grants = parse_grants(
        '[services.terminal]\nusers = ["user-dan-0003"]\nemail_domains = ["*"]\n'
    )
    # A named user is admitted to a non-link-shareable app as before; a stranger is not.
    assert (
        grants.allows("user-dan-0003", "", "terminal", _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "terminal", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )


def test_an_address_ending_in_the_wildcard_is_not_a_domain_match() -> None:
    grants = parse_grants(_LINK_GRANTS)
    assert grants.services["terminal"].allows_email_domain("someone@*") is False
    assert (
        grants.allows(_NOBODY, "someone@*", "terminal", _GRANTABLE, _LINK_SHAREABLE)
        is False
    )


def test_a_workspace_wildcard_is_inert_but_reported_and_kept() -> None:
    grants = parse_grants(
        '[workspace]\nemail_domains = ["*", "imbue.com"]\n\n[services.web]\nusers = ["user-a"]\n'
    )
    assert grants.ignored_workspace_wildcard is True
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", None, _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "web", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert grants.allows_any(_NOBODY, "stranger@nowhere.dev", _GRANTABLE) is False
    assert grants.workspace.allows_email_domain("stranger@nowhere.dev") is False
    # The real domain grant beside it still works, and a rewrite keeps the entry for the owner to see and remove.
    assert (
        grants.allows(_NOBODY, "anyone@imbue.com", None, _GRANTABLE, _LINK_SHAREABLE)
        is True
    )
    assert parse_grants(render_grants(grants)).workspace.email_domains == {
        "*",
        "imbue.com",
    }
    assert parse_grants(_FULL_GRANTS).ignored_workspace_wildcard is False


def test_allows_any_never_counts_a_link_only_wildcard() -> None:
    grants = parse_grants(_LINK_GRANTS)
    assert grants.allows_any(_NOBODY, "stranger@nowhere.dev", _GRANTABLE) is False
    assert grants.allows_any("user-erin-0001", "", _GRANTABLE) is True


@pytest.mark.parametrize("entry", ["*", "@*", " * ", " @* "])
def test_wildcard_spellings_normalise_to_the_sentinel(entry: str) -> None:
    grants = parse_grants(f'[services.web]\nemail_domains = ["{entry}"]\n')
    assert grants.services["web"].email_domains == {LINK_ONLY_EMAIL_DOMAIN}
    assert grants.link_open_app_names() == frozenset({"web"})
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "web", _GRANTABLE, _LINK_SHAREABLE
        )
        is True
    )


def test_a_wildcard_subdomain_pattern_is_not_the_link_only_wildcard() -> None:
    grants = parse_grants('[services.web]\nemail_domains = ["*.example.com"]\n')
    assert grants.link_open_app_names() == frozenset()
    assert (
        grants.allows(
            _NOBODY, "stranger@nowhere.dev", "web", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )
    assert (
        grants.allows(
            _NOBODY, "someone@sub.example.com", "web", _GRANTABLE, _LINK_SHAREABLE
        )
        is False
    )


def test_link_open_app_names_lists_only_tables_carrying_the_wildcard() -> None:
    text = _LINK_GRANTS + '\n[services.docs]\nemails = ["reviewer@example.com"]\n'
    assert parse_grants(text).link_open_app_names() == frozenset({"web", "terminal"})
    assert parse_grants(_FULL_GRANTS).link_open_app_names() == frozenset()


def test_granted_app_names_includes_a_wildcard_only_app() -> None:
    assert parse_grants(_LINK_GRANTS).granted_app_names() == {"web", "terminal"}


def test_render_and_upgrade_invites_keep_the_wildcard() -> None:
    text = '[services.web]\nemails = ["bob@example.com"]\nemail_domains = ["*"]\n'
    assert parse_grants(render_grants(parse_grants(text))).services[
        "web"
    ].email_domains == {"*"}
    upgraded = upgrade_invites(parse_grants(text), "bob@example.com", "user-bob-4471")
    assert upgraded is not None
    assert upgraded.services["web"].users == {"user-bob-4471"}
    assert upgraded.services["web"].email_domains == {"*"}


def test_upgrade_invites_in_file_keeps_the_wildcard(tmp_path: Path) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(
        '[services.web]\nemails = ["bob@example.com"]\nemail_domains = ["*"]\n'
    )
    assert (
        upgrade_invites_in_file(grants_path, "bob@example.com", "user-bob-4471") is True
    )
    assert load_grants(grants_path).services["web"].email_domains == {"*"}


def test_set_link_only_in_file_round_trips_and_leaves_every_other_entry(
    tmp_path: Path,
) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(_FULL_GRANTS)
    before = parse_grants(_FULL_GRANTS)

    assert set_link_only_in_file(grants_path, "web", True) is True
    enabled = load_grants(grants_path)
    assert enabled.services["web"].email_domains == {"partner.org", "*"}
    assert enabled.services["web"].emails == {"carol@example.com"}
    assert enabled.workspace.users == {"user-erin-0001"}
    assert enabled.workspace.emails == {"bob@example.com"}
    assert enabled.workspace.email_domains == {"imbue.com"}
    assert (grants_path.stat().st_mode & 0o777) == 0o600

    assert set_link_only_in_file(grants_path, "web", False) is True
    assert render_grants(load_grants(grants_path)) == render_grants(before)
    # No temp file survives the rename.
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [
        "share_grants.toml",
        "share_grants.toml.lock",
    ]


def test_atomic_write_creates_the_temporary_file_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes_at_replace: list[int] = []
    real_replace = os.replace

    def capture_mode(source: str | Path, destination: str | Path) -> None:
        modes_at_replace.append(stat.S_IMODE(Path(source).stat().st_mode))
        real_replace(source, destination)

    monkeypatch.setattr(grants_module.os, "replace", capture_mode)
    destination = tmp_path / "settings.json"

    write_text_atomic(destination, "{}\n", 0o600)

    assert modes_at_replace == [0o600]
    assert destination.read_text() == "{}\n"


def test_set_link_only_in_file_is_idempotent(tmp_path: Path) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(_FULL_GRANTS)
    assert set_link_only_in_file(grants_path, "web", False) is False
    assert set_link_only_in_file(grants_path, "absent", False) is False
    assert grants_path.read_text() == _FULL_GRANTS
    assert set_link_only_in_file(grants_path, "web", True) is True
    after_enable = grants_path.read_text()
    assert set_link_only_in_file(grants_path, "web", True) is False
    assert grants_path.read_text() == after_enable


def test_set_link_only_in_file_enables_two_apps_independently(tmp_path: Path) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text('[workspace]\nusers = ["user-erin-0001"]\n')
    assert set_link_only_in_file(grants_path, "web", True) is True
    assert set_link_only_in_file(grants_path, "docs", True) is True
    assert load_grants(grants_path).link_open_app_names() == frozenset({"web", "docs"})

    assert set_link_only_in_file(grants_path, "web", False) is True
    after = load_grants(grants_path)
    assert after.link_open_app_names() == frozenset({"docs"})
    # The table the wildcard alone filled is gone; the workspace grant is untouched.
    assert set(after.services) == {"docs"}
    assert after.workspace.users == {"user-erin-0001"}
    shareable = frozenset({"web", "docs"})
    assert (
        after.allows(_NOBODY, "stranger@nowhere.dev", "docs", shareable, shareable)
        is True
    )
    assert (
        after.allows(_NOBODY, "stranger@nowhere.dev", "web", shareable, shareable)
        is False
    )


def test_set_link_only_in_file_keeps_a_table_that_still_names_someone(
    tmp_path: Path,
) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(
        '[services.web]\nusers = ["user-a"]\nemail_domains = ["*"]\n'
    )
    assert set_link_only_in_file(grants_path, "web", False) is True
    after = load_grants(grants_path)
    assert after.services["web"].users == {"user-a"}
    assert after.services["web"].email_domains == set()


def test_set_link_only_in_file_with_no_document(tmp_path: Path) -> None:
    grants_path = tmp_path / "secrets" / "share_grants.toml"
    assert set_link_only_in_file(grants_path, "web", False) is False
    assert not grants_path.exists()

    assert set_link_only_in_file(grants_path, "web", True) is True
    created = load_grants(grants_path)
    assert created.link_open_app_names() == frozenset({"web"})
    assert created.workspace.users == set()
    assert (grants_path.stat().st_mode & 0o777) == 0o600


def test_set_link_only_in_file_never_overwrites_a_malformed_document(
    tmp_path: Path,
) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text("not toml [[")
    with pytest.raises(GrantsError):
        set_link_only_in_file(grants_path, "web", True)
    assert grants_path.read_text() == "not toml [["


def test_an_app_row_with_no_excluding_flag_set_is_link_shareable() -> None:
    assert is_link_shareable_app({"name": "notes"})
    assert is_link_shareable_app(
        {"name": "notes", "internal": False, "system": False, "critical": False}
    )


@pytest.mark.parametrize("flag", LINK_SHARING_EXCLUDING_FLAGS)
def test_any_one_excluding_flag_keeps_an_app_from_being_link_shared(flag: str) -> None:
    assert not is_link_shareable_app({"name": "terminal", flag: True})


@pytest.mark.parametrize("value", ["false", "no", 0, None, [], {}])
def test_an_excluding_flag_that_is_not_a_literal_false_fails_closed(
    value: object,
) -> None:
    for flag in LINK_SHARING_EXCLUDING_FLAGS:
        assert not is_link_shareable_app({"name": "notes", flag: value})
