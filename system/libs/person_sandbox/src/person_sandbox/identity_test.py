import hashlib

import pytest

from person_sandbox.errors import IdentityError
from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import NotOwnerError
from person_sandbox.errors import VisitingAgentError
from person_sandbox.identity import OWNER_PERSON_KEY
from person_sandbox.identity import check_safe_name
from person_sandbox.identity import person_key
from person_sandbox.identity import require_owner
from person_sandbox.identity import viewer_from_header
from person_sandbox.identity import viewer_from_request
from person_sandbox.testing import identity_header


def test_no_header_is_the_owner() -> None:
    for raw in (None, "", "   "):
        viewer = viewer_from_header(raw)
        assert viewer.is_owner and viewer.person_key == OWNER_PERSON_KEY


def test_the_owner_flag_makes_the_owner_whatever_the_user_id() -> None:
    viewer = viewer_from_header(identity_header(owner=True, user_id="owner-id", email="owner@example.com"))
    assert viewer.is_owner
    assert viewer.person_key == OWNER_PERSON_KEY
    assert viewer.email == "owner@example.com"


def test_a_visitor_is_filed_under_a_hash_of_their_user_id() -> None:
    viewer = viewer_from_header(identity_header(owner=False, user_id="user-a", email="a@example.com"))
    assert not viewer.is_owner
    assert viewer.person_key == "u-" + hashlib.sha256(b"user-a").hexdigest()[:24]
    assert "user-a" not in viewer.person_key
    assert viewer.user_id == "user-a" and viewer.email == "a@example.com"


def test_person_key_is_a_fixed_prefix_and_24_hex_digits_of_sha256() -> None:
    # "u-" + sha256(user_id)[:24]: a stable folder name an app can rely on across versions.
    assert person_key("abc") == "u-ba7816bf8f01cfea414140de"


def test_person_key_ignores_surrounding_space_and_refuses_an_empty_id() -> None:
    assert person_key(" user-a ") == person_key("user-a")
    with pytest.raises(IdentityError):
        person_key("  ")


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[1, 2]",
        '{"user_id": "x"}',
        '{"owner": "false", "user_id": "x"}',
        '{"owner": false}',
        '{"owner": false, "user_id": "  "}',
    ],
)
def test_a_present_header_that_names_nobody_is_refused(raw: str) -> None:
    with pytest.raises(IdentityError):
        viewer_from_header(raw)


def test_a_visiting_agent_is_refused_unless_the_app_opts_in() -> None:
    raw = identity_header(owner=False, agent_id="grant-1")
    with pytest.raises(VisitingAgentError):
        viewer_from_header(raw)
    agent = viewer_from_header(raw, allow_agents=True)
    assert agent.is_agent and not agent.is_owner
    assert agent.person_key.startswith("a-") and "grant-1" not in agent.person_key


def test_viewer_from_request_reads_the_header_from_a_request() -> None:
    class _Request:
        headers = {"X-Imbue-Identity": identity_header(owner=False, user_id="user-b")}

    assert viewer_from_request(_Request()).person_key == person_key("user-b")


def test_require_owner_refuses_a_visitor() -> None:
    assert require_owner(viewer_from_header(None)).is_owner
    with pytest.raises(NotOwnerError):
        require_owner(viewer_from_header(identity_header(owner=False, user_id="user-a")))


@pytest.mark.parametrize("name", ["", "../x", "a/b", "a b", "x" * 65, ".key"])
def test_unsafe_names_are_refused(name: str) -> None:
    with pytest.raises(InvalidNameError):
        check_safe_name(name, "test name")
