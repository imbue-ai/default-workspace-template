"""Tests for sign-in flows.

Only the paths that do not need a live CLI: the paste lanes (which are file writes), the
shape mapping the modal branches on, and the lifecycle around a flow. Driving a real PTY
belongs in a manual check against the actual binaries, not here -- a fake terminal would
only assert that our fake behaves like our fake. The one exception spawns a stand-in on a
real PTY, because what it checks is the environment our spawn hands the child.
"""

import itertools
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest
from workspace_layout.primitives import ProviderCredentialKind

from imbue.chat.accounts import AccountError
from imbue.chat.accounts import CREDENTIAL_KIND_FILENAME
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import choose_default_account
from imbue.chat.accounts import harness_for
from imbue.chat.accounts import read_credential_kind
from imbue.chat.accounts import read_index
from imbue.chat.harnesses.antigravity.account_binding import AntigravityAccountBinding
from imbue.chat.harnesses.antigravity.account_binding import gemini_api_key_path
from imbue.chat.harnesses.antigravity.account_binding import gemini_base_url_path
from imbue.chat.harnesses.antigravity.model_list import agy_model_list_path
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.auth_flows import FlowError
from imbue.chat.harnesses.auth_flows import FlowShape
from imbue.chat.harnesses.auth_flows import FlowState
from imbue.chat.harnesses.auth_flows import flow_shape
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import LANES
from imbue.chat.harnesses.lanes import get_method
from imbue.chat.harnesses.lanes import method_credential_kind
from imbue.chat.harnesses.sign_in_relay import RelayCallbackError
from imbue.chat.harnesses.signed_in import SignedIn
from imbue.chat.testing import FakePexpectProcess
from imbue.chat.testing import put_stand_in_cli_on_path


@pytest.fixture
def service(tmp_path: Path) -> AuthFlowService:
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    return AuthFlowService.create(home=tmp_path, work_dir=work_dir, probe=lambda *_a: SignedIn.YES)


# Full length on purpose: the agy scrape sets a min_length floor precisely so a wrapped
# fragment is not mistaken for the value, and a short stand-in here would be rejected by
# that floor -- correctly, which would make this fixture test the wrong thing.
_AGY_URL = (
    "https://accounts.google.com/o/oauth2/auth?access_type=offline"
    "&client_id=1071006060591-tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com"
    "&code_challenge=9fuIJX-6PD-u-QvPY_btAKGMHhWAuTs9lGODa0VdoZI&code_challenge_method=S256"
    "&prompt=consent&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback"
    "&response_type=code&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcloud-platform"
    "+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fuserinfo.email"
    "+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fuserinfo.profile"
    "+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcclog"
    "+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fexperimentsandconfigs"
    "+https%3A%2F%2Fwww.googleapis.com%2Fauth%2Faicode+openid&state=4EarbJyLzNfxxfqUQhC3-A"
)


def test_the_shape_comes_from_the_method_not_the_harness() -> None:
    """Two providers share Pi and disagree, and OpenAI inverts the flow entirely -- so the
    client cannot derive this from the harness."""
    assert flow_shape(get_method("anthropic", "subscription")) is FlowShape.URL_THEN_CODE
    # codex prints a code the user types into the browser; nothing comes back.
    assert flow_shape(get_method("openai", "device")) is FlowShape.CODE_THEN_WAIT
    assert flow_shape(get_method("opencode-go", "api_key")) is FlowShape.PASTE
    assert flow_shape(get_method("anthropic", "api_key")) is FlowShape.PASTE
    # The same lane as the device flow above, with the other shape.
    assert flow_shape(get_method("openai", "api_key")) is FlowShape.PASTE
    # grok asks its own server whether the page was approved, so nothing comes back from it.
    assert flow_shape(get_method("grok", "cursor")) is FlowShape.URL_THEN_WAIT


def test_a_paste_flow_writes_pi_auth_json_and_commits(service: AuthFlowService, tmp_path: Path) -> None:
    started = service.start("opencode-go", "api_key")
    assert started.shape is FlowShape.PASTE
    # Minting alone commits nothing.
    assert read_index(tmp_path).accounts == ()

    status = service.submit_key(started.flow_id, "sk-test-123", "opencode-go")

    assert status.state is FlowState.OK
    assert status.account_id is not None
    (account,) = read_index(tmp_path).accounts
    auth = json.loads((tmp_path / ".minds" / "accounts" / account.id / "auth.json").read_text())
    assert auth == {"opencode-go": {"type": "api_key", "key": "sk-test-123"}}


def _key_sign_in(service: AuthFlowService, lane_id: str, key: str) -> str:
    started = service.start(lane_id, "api_key")
    status = service.submit_key(started.flow_id, key)
    assert status.account_id is not None
    return status.account_id


def test_the_first_sign_in_of_a_pending_first_run_is_pinned_as_the_default(tmp_path: Path) -> None:
    """Anthropic then OpenAI on the first run's provider page: the first conversation runs on Anthropic."""
    during_the_step = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        is_first_run_provider_step_pending=lambda: True,
    )

    first = _key_sign_in(during_the_step, "anthropic", "sk-ant-xyz")
    second = _key_sign_in(during_the_step, "openai", "sk-openai-123")

    index = read_index(tmp_path)
    assert index.default_account == first
    assert index.mru == second
    chosen = choose_default_account(index)
    assert chosen is not None and chosen.id == first

    # The pin outlives the step: a sign-in made once the page has been left moves only the most recently used.
    after_the_step = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        is_first_run_provider_step_pending=lambda: False,
    )
    third = _key_sign_in(after_the_step, "opencode-go", "sk-test-123")
    index = read_index(tmp_path)
    assert index.default_account == first
    assert index.mru == third


def test_a_sign_in_with_no_first_run_pending_pins_nothing(service: AuthFlowService, tmp_path: Path) -> None:
    _key_sign_in(service, "anthropic", "sk-ant-xyz")
    latest = _key_sign_in(service, "openai", "sk-openai-123")

    index = read_index(tmp_path)
    assert index.default_account is None
    assert index.mru == latest


def test_credentials_adopted_during_a_pending_first_run_are_pinned_as_the_default(tmp_path: Path) -> None:
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        is_first_run_provider_step_pending=lambda: True,
    )

    adopted = service.adopt_claude_credentials("sk-ant-api03-" + "A" * 40)
    _key_sign_in(service, "openai", "sk-openai-123")

    assert read_index(tmp_path).default_account == adopted.id


def test_the_key_file_is_not_world_readable(service: AuthFlowService, tmp_path: Path) -> None:
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "sk-test-123", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    path = tmp_path / ".minds" / "accounts" / account.id / "auth.json"
    assert path.stat().st_mode & 0o077 == 0


def test_exactly_one_provider_is_written_per_folder(service: AuthFlowService, tmp_path: Path) -> None:
    """pi's auth.json is a map and would happily hold several. One per folder is our rule,
    and it is what keeps an account's model list scoped to the provider its row claims."""
    first = service.start("api-key", "api_key")
    service.submit_key(first.flow_id, "key-a", "openrouter")
    second = service.start("api-key", "api_key")
    service.submit_key(second.flow_id, "key-b", "groq")

    for account in read_index(tmp_path).accounts:
        auth = json.loads((tmp_path / ".minds" / "accounts" / account.id / "auth.json").read_text())
        assert len(auth) == 1


def test_the_key_lane_names_the_account_after_the_provider(service: AuthFlowService, tmp_path: Path) -> None:
    """Otherwise two keys are both "API key (Pi)" and indistinguishable."""
    started = service.start("api-key", "api_key")
    service.submit_key(started.flow_id, "key-a", "openrouter")
    (account,) = read_index(tmp_path).accounts
    assert account.display == "OpenRouter"


def test_a_claude_key_lands_in_the_account_settings_env(service: AuthFlowService, tmp_path: Path) -> None:
    started = service.start("anthropic", "api_key")
    service.submit_key(started.flow_id, "sk-ant-xyz", None)
    (account,) = read_index(tmp_path).accounts
    settings = json.loads((tmp_path / ".minds" / "accounts" / account.id / "settings.json").read_text())
    assert settings["env"]["ANTHROPIC_API_KEY"] == "sk-ant-xyz"


def test_a_codex_key_lands_in_the_account_auth_json(service: AuthFlowService, tmp_path: Path) -> None:
    """The file codex reads its credential from, written directly in its API-key shape rather than
    the token shape a device login leaves there -- which is what makes an OpenAI account mintable
    without a person at a browser."""
    started = service.start("openai", "api_key")
    assert started.shape is FlowShape.PASTE

    status = service.submit_key(started.flow_id, "sk-openai-123")

    assert status.state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    assert account.display == "OpenAI"
    assert harness_for(account) is HarnessType.CODEX
    account_path = tmp_path / ".minds" / "accounts" / account.id
    path = account_path / "auth.json"
    assert json.loads(path.read_text()) == {"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai-123"}
    # codex writes its own auth.json 0600, and this file holds the same secret.
    assert path.stat().st_mode & 0o077 == 0
    # A device login writes its own credential wherever codex keeps one; a paste writes this file
    # and nothing else, so the store pin beside it is what decides whether codex reads it at all.
    assert 'cli_auth_credentials_store = "file"' in (account_path / "config.toml").read_text()


def test_seeding_happens_before_the_credential_is_written(service: AuthFlowService, tmp_path: Path) -> None:
    """An unseeded claude account boots into the onboarding dialogs and never signals
    readiness, which gets the agent destroyed."""
    started = service.start("anthropic", "api_key")
    service.submit_key(started.flow_id, "sk-ant-xyz", None)
    (account,) = read_index(tmp_path).accounts
    assert (tmp_path / ".minds" / "accounts" / account.id / ".claude.json").exists()


def test_starting_a_second_flow_abandons_the_first(service: AuthFlowService) -> None:
    first = service.start("opencode-go", "api_key")
    service.start("api-key", "api_key")
    with pytest.raises(FlowError):
        service.submit_key(first.flow_id, "too-late", "openrouter")


def test_an_abandoned_flow_leaves_no_folder_behind(service: AuthFlowService, tmp_path: Path) -> None:
    service.start("opencode-go", "api_key")
    root = tmp_path / ".minds" / "accounts"
    abandoned = {p.name for p in root.iterdir() if p.is_dir()}
    assert len(abandoned) == 1

    service.start("api-key", "api_key")

    # The first folder is gone, not merely uncommitted -- it may hold a real credential.
    surviving = {p.name for p in root.iterdir() if p.is_dir()}
    assert abandoned & surviving == set()
    assert read_index(tmp_path).accounts == ()


def test_abort_removes_the_folder(service: AuthFlowService, tmp_path: Path) -> None:
    started = service.start("opencode-go", "api_key")
    service.abort(started.flow_id)
    assert read_index(tmp_path).accounts == ()
    with pytest.raises(FlowError):
        service.poll(started.flow_id)


def test_a_stale_flow_id_is_refused(service: AuthFlowService) -> None:
    with pytest.raises(FlowError):
        service.poll("not-a-flow")


def test_a_paste_flow_polls_as_pending_until_it_is_given_a_key(service: AuthFlowService) -> None:
    started = service.start("opencode-go", "api_key")
    assert service.poll(started.flow_id).state is FlowState.PENDING


def test_submitting_a_code_to_a_paste_flow_is_refused(service: AuthFlowService) -> None:
    started = service.start("opencode-go", "api_key")
    with pytest.raises(FlowError):
        service.submit_code(started.flow_id, "1234")


def test_re_authenticating_reuses_the_folder_so_bound_chats_recover(service: AuthFlowService, tmp_path: Path) -> None:
    """A new folder would orphan every agent already bound to the old one -- their label
    points at an id that no longer resolves, with no repair path."""
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "old-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts

    again = service.start("opencode-go", "api_key", account_id=account.id)
    service.submit_key(again.flow_id, "new-key", "opencode-go")

    path = tmp_path / ".minds" / "accounts" / account.id / "auth.json"
    assert json.loads(path.read_text())["opencode-go"]["key"] == "new-key"


def test_signing_in_again_through_another_provider_says_to_pick_the_account_from_the_list(
    service: AuthFlowService, tmp_path: Path
) -> None:
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "a-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts

    with pytest.raises(FlowError) as refused:
        service.start("api-key", "api_key", account_id=account.id)

    assert refused.value.user_facing_message == (
        "That account signs in a different way -- pick it from the provider list instead."
    )
    assert "opencode-go" in str(refused.value)


def test_re_authenticating_an_unknown_account_is_refused(service: AuthFlowService) -> None:
    """The index answers this now, not `is_dir()` -- so the error names the account."""
    with pytest.raises(AccountError):
        service.start("opencode-go", "api_key", account_id="nope")


def test_a_value_the_key_pacing_already_read_is_not_waited_for_again(tmp_path: Path) -> None:
    """Pacing the keystrokes reads the PTY, so the value can arrive before we ask for it.

    `expect` cannot match bytes another read has already consumed. Before this was
    handled, agy -- whose menu answers the moment Enter lands -- had its URL pulled in
    by the key-gap drain and then timed out waiting for it, with the answer in hand.
    The second scripted `expect` returns the TIMEOUT index, so reaching it fails.
    """
    process = FakePexpectProcess(
        [(0, "Select login method:"), (2, "")],
        drain_chunks=[f"Visit {_AGY_URL}\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )

    started = service.start("google", "oauth")

    assert started.url == _AGY_URL


def test_a_cli_that_never_announces_success_is_decided_by_its_probe(tmp_path: Path) -> None:
    """agy prints no success line and does not exit -- it drops into its chat TUI.

    Gating the probe on the CLI being "done talking" meant a completed agy sign-in stayed
    PENDING forever: no success pattern to match, no exit to read as success, and a process
    still very much alive. The probe is the only thing that can say yes, so it has to run
    while the CLI is still running.
    """
    process = FakePexpectProcess(
        [(0, "Select login method:"), (0, f"Visit {_AGY_URL}")],
        drain_chunks=[f"Visit {_AGY_URL}\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("google", "oauth")

    # The CLI is alive and silent, exactly as agy is after a successful sign-in.
    status = service.submit_code(started.flow_id, "4/0Aexample")

    # It reached the probe rather than parking on PENDING. Asserting OK specifically is what
    # makes this test mean anything: the fixture's probe says YES, so reaching it gives OK and
    # not reaching it gives PENDING -- and accepting either would accept the bug it is named
    # after.
    assert status.state is FlowState.OK
    assert read_index(tmp_path).accounts != (), "reaching the probe is what commits the account"


def test_the_probe_is_not_run_before_the_code_is_handed_over(tmp_path: Path) -> None:
    """It is a network call, and before the browser round trip the answer is a foregone no."""
    process = FakePexpectProcess(
        [(0, "Select login method:"), (0, f"Visit {_AGY_URL}")],
        drain_chunks=[f"Visit {_AGY_URL}\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("google", "oauth")

    assert service.poll(started.flow_id).state is FlowState.PENDING
    assert service._session is not None and not service._session.code_submitted


def test_a_key_the_harness_will_not_accept_fails_at_the_field(tmp_path: Path) -> None:
    """Writing the file is not the harness accepting it.

    A provider id we got wrong, or a schema that drifted, produces a file pi reads as "No
    usable API key is configured" -- which used to commit anyway and surface later as a chat
    that silently could not take a turn. It now fails while the user is still looking at the
    field they typed into.
    """
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.NO)
    started = service.start("api-key", "api_key")

    status = service.submit_key(started.flow_id, "sk-wrong", "groq")

    assert status.state is FlowState.FAILED
    assert read_index(tmp_path).accounts == ()


def test_a_probe_that_cannot_run_does_not_throw_the_key_away(tmp_path: Path) -> None:
    """UNKNOWN is "the check failed", not "the key is bad" -- and the user just pasted it."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.UNKNOWN)
    started = service.start("api-key", "api_key")

    status = service.submit_key(started.flow_id, "sk-probably-fine", "groq")

    assert status.state is FlowState.OK
    assert len(read_index(tmp_path).accounts) == 1


def test_an_abandoned_re_auth_leaves_the_live_account_alone(service: AuthFlowService, tmp_path: Path) -> None:
    """Aborting a re-auth must not delete the account it is re-authenticating.

    A re-auth adopts a COMMITTED folder, so a failure path that discards unconditionally means
    pressing Back, closing the modal or letting the deadline pass takes the credential with it
    and orphans every chat bound to that id.
    """
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "live-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    path = tmp_path / ".minds" / "accounts" / account.id / "auth.json"

    again = service.start("opencode-go", "api_key", account_id=account.id)
    service.abort(again.flow_id)

    assert path.exists(), "aborting a re-auth deleted the account it was re-authenticating"
    assert json.loads(path.read_text())["opencode-go"]["key"] == "live-key"
    assert read_index(tmp_path).accounts == (account,)


@pytest.mark.parametrize(
    ("lane_id", "key_provider"),
    # Both sinks that write an account's auth.json, since the rollback restores whatever the
    # lane's sink put there and the per-lane part of it is naming that file at all.
    [("opencode-go", "opencode-go"), ("openai", None)],
)
def test_a_rejected_re_auth_key_puts_the_working_one_back(
    tmp_path: Path, lane_id: str, key_provider: str | None
) -> None:
    """The probe needs the file in place to answer, so the write comes first -- but the
    folder is a live account, and a rejected key left there breaks every bound agent
    silently, at its next turn, with the row still saying the account is fine."""
    verdicts = [SignedIn.YES, SignedIn.NO]
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: verdicts.pop(0))
    started = service.start(lane_id, "api_key")
    service.submit_key(started.flow_id, "good-key", key_provider)
    (account,) = read_index(tmp_path).accounts
    path = tmp_path / ".minds" / "accounts" / account.id / "auth.json"
    accepted = path.read_text()
    assert "good-key" in accepted

    again = service.start(lane_id, "api_key", account_id=account.id)
    status = service.submit_key(again.flow_id, "bad-key", key_provider)

    assert status.state is FlowState.FAILED
    # Byte for byte what the accepted key wrote: a restore that put the key back but lost the rest
    # of the file would leave the account just as broken.
    assert path.read_text() == accepted
    assert read_index(tmp_path).accounts == (account,)


def test_a_rejected_first_key_leaves_no_folder_behind(tmp_path: Path) -> None:
    """The other half of the same rule: a folder this flow minted IS ours to remove."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.NO)
    started = service.start("opencode-go", "api_key")

    assert service.submit_key(started.flow_id, "bad", "opencode-go").state is FlowState.FAILED
    assert list((tmp_path / ".minds" / "accounts").glob("*/")) == []


def test_an_account_id_that_is_a_path_is_refused(service: AuthFlowService) -> None:
    """`Path` joins swallow an absolute segment whole and ".." walks out of the root, and
    every failure path removes the resolved directory -- so an id off the wire has to be
    resolved through the index, not the filesystem."""
    for hostile in ("../..", "/home/user/workspace", "../../.claude"):
        with pytest.raises((FlowError, AccountError)):
            service.start("opencode-go", "api_key", account_id=hostile)


# a method whose credential is printed, not persisted by the CLI

_OAT = "sk-ant-oat01-" + "A" * 80


def test_a_minted_token_is_written_into_the_account(tmp_path: Path) -> None:
    """`claude setup-token` prints a 1-year token and persists NOTHING -- its credential-store
    write is on the other arm of the OAuth completion. The token has to come off the screen
    and into the account, or the probe reads an empty folder and the flow fails with a valid
    token sitting in the pane."""
    process = FakePexpectProcess(
        [(0, "Visit https://claude.ai/oauth/authorize?code=1")],
        drain_chunks=["Visit https://claude.ai/oauth/authorize?code=1\r\n", f"{_OAT}\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("anthropic", "setup_token")
    process.exit()

    status = service.poll(started.flow_id)

    assert status.state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    settings = json.loads((tmp_path / ".minds" / "accounts" / account.id / "settings.json").read_text())
    assert settings["env"] == {"CLAUDE_CODE_OAUTH_TOKEN": _OAT}


def test_a_token_flow_that_prints_nothing_fails_rather_than_committing(tmp_path: Path) -> None:
    """Committing here would offer an account whose folder holds no credential at all."""
    process = FakePexpectProcess(
        [(0, "Visit https://claude.ai/oauth/authorize?code=1")],
        drain_chunks=["Visit https://claude.ai/oauth/authorize?code=1\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("anthropic", "setup_token")
    process.exit()

    assert service.poll(started.flow_id).state is FlowState.FAILED
    assert read_index(tmp_path).accounts == ()


def test_a_token_flow_still_running_keeps_waiting(tmp_path: Path) -> None:
    """The token appears well after the URL does; a poll in between is not a failure."""
    process = FakePexpectProcess(
        [(0, "Visit https://claude.ai/oauth/authorize?code=1")],
        drain_chunks=["Visit https://claude.ai/oauth/authorize?code=1\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("anthropic", "setup_token")

    assert service.poll(started.flow_id).state is FlowState.PENDING


def test_a_bare_oauth_token_pasted_into_the_key_field_is_not_read_as_an_api_key(
    tmp_path: Path,
) -> None:
    """They are different managed keys and claude reads them from different variables, so
    filing a token under ANTHROPIC_API_KEY leaves the account signed out."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    started = service.start("anthropic", "api_key")

    service.submit_key(started.flow_id, _OAT)

    (account,) = read_index(tmp_path).accounts
    settings = json.loads((tmp_path / ".minds" / "accounts" / account.id / "settings.json").read_text())
    assert settings["env"] == {"CLAUDE_CODE_OAUTH_TOKEN": _OAT}


def test_a_pasted_api_key_is_approved_so_claude_does_not_challenge_it(tmp_path: Path) -> None:
    """Interactive claude blocks on a "do you want to use this API key?" dialog for any key
    it has not been told about -- and blocks before signalling ready, so `mngr create`
    destroys the agent on its readiness timeout."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    started = service.start("anthropic", "api_key")

    service.submit_key(started.flow_id, "sk-ant-api03-" + "B" * 40)

    (account,) = read_index(tmp_path).accounts
    config = json.loads((tmp_path / ".minds" / "accounts" / account.id / ".claude.json").read_text())
    assert config["customApiKeyResponses"]["approved"], "the key was not pre-approved"


def test_re_keying_through_imbue_reuses_its_own_account(tmp_path: Path) -> None:
    """The keys page posts on every visit. A fresh account per visit leaves a row per
    re-key, all but the newest holding a dead credential -- and the newest silently becoming
    the account every new chat launches on."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)

    first = service.adopt_claude_credentials("sk-ant-api03-" + "A" * 40)
    second = service.adopt_claude_credentials("sk-ant-api03-" + "B" * 40)

    assert second.id == first.id
    assert len(read_index(tmp_path).accounts) == 1
    settings = json.loads((tmp_path / ".minds" / "accounts" / first.id / "settings.json").read_text())
    assert settings["env"]["ANTHROPIC_API_KEY"].endswith("B" * 40)


def test_re_keying_does_not_overwrite_a_browser_sign_in(tmp_path: Path) -> None:
    """Both live on the anthropic lane, so matching on the lane alone would let the keys
    page silently replace the credential the user signed in with."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    started = service.start("anthropic", "api_key")
    service.submit_key(started.flow_id, "sk-ant-api03-" + "C" * 40)
    (signed_in,) = read_index(tmp_path).accounts

    adopted = service.adopt_claude_credentials("sk-ant-api03-" + "D" * 40)

    assert adopted.id != signed_in.id
    settings = json.loads((tmp_path / ".minds" / "accounts" / signed_in.id / "settings.json").read_text())
    assert settings["env"]["ANTHROPIC_API_KEY"].endswith("C" * 40)


def test_a_first_sign_in_clears_nothing(tmp_path: Path) -> None:
    """There is nothing to take away, and nothing to put back if it fails."""
    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service = AuthFlowService.create(
        home=tmp_path, work_dir=tmp_path / "work", spawner=lambda *_a, **_k: process, probe=lambda *_a: SignedIn.NO
    )
    started = service.start("google", "oauth")
    service.abort(started.flow_id)

    assert read_index(tmp_path).accounts == ()


def test_a_successful_re_auth_restarts_the_chats_bound_to_that_account(tmp_path: Path) -> None:
    """Re-auth is only worth doing if the chats come back, and they do not on their own:
    claude reads its settings env at process start, and nothing establishes that codex's
    daemon re-reads a swapped credential."""
    restarted: list[str] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        restart_bound_agents=restarted.append,
    )
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "first-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    assert restarted == [], "a first sign-in has no chats to restart"

    again = service.start("opencode-go", "api_key", account_id=account.id)
    service.submit_key(again.flow_id, "second-key", "opencode-go")

    assert restarted == [account.id]


def test_every_sign_in_that_lands_is_announced_and_a_failed_one_is_not(tmp_path: Path) -> None:
    """The account's cloud connections are read when it signs in, a first time or again: the hook hears of each
    committed sign-in, with the account it landed in."""
    verdicts = [SignedIn.YES, SignedIn.YES, SignedIn.NO]
    signed_in: list[str] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: verdicts.pop(0),
        on_signed_in=lambda account: signed_in.append(account.id),
    )
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "first-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    assert signed_in == [account.id]

    again = service.start("opencode-go", "api_key", account_id=account.id)
    service.submit_key(again.flow_id, "second-key", "opencode-go")
    assert signed_in == [account.id, account.id]

    failed = service.start("opencode-go", "api_key", account_id=account.id)
    assert service.submit_key(failed.flow_id, "bad", "opencode-go").state is FlowState.FAILED
    assert signed_in == [account.id, account.id]


def test_every_committed_account_is_announced_with_whether_the_sign_in_added_it(tmp_path: Path) -> None:
    """A first sign-in adds an account, a sign-in again to it does not, and one that fails commits nothing. Each
    says the kind of credential it stored, which the account's folder keeps for its removal."""
    verdicts = [SignedIn.YES, SignedIn.YES, SignedIn.NO]
    committed: list[tuple[str, str, bool, ProviderCredentialKind]] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: verdicts.pop(0),
        on_account_committed=lambda account, is_new_account, credential_kind: committed.append(
            (account.id, account.lane, is_new_account, credential_kind)
        ),
    )
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "first-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    api_key = ProviderCredentialKind.API_KEY
    assert committed == [(account.id, "opencode-go", True, api_key)]
    assert read_credential_kind(account.id, tmp_path) is api_key

    again = service.start("opencode-go", "api_key", account_id=account.id)
    service.submit_key(again.flow_id, "second-key", "opencode-go")
    assert committed == [(account.id, "opencode-go", True, api_key), (account.id, "opencode-go", False, api_key)]

    failed = service.start("opencode-go", "api_key", account_id=account.id)
    assert service.submit_key(failed.flow_id, "bad", "opencode-go").state is FlowState.FAILED
    assert len(committed) == 2


def test_a_credential_kind_that_cannot_be_recorded_still_lets_the_sign_in_land_and_be_announced(
    tmp_path: Path,
) -> None:
    committed: list[ProviderCredentialKind] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        on_account_committed=lambda _account, _is_new_account, credential_kind: committed.append(credential_kind),
    )
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "first-key", "opencode-go")
    (account,) = read_index(tmp_path).accounts
    record = account_dir(account.id, tmp_path) / CREDENTIAL_KIND_FILENAME
    record.unlink()
    record.mkdir()

    again = service.start("opencode-go", "api_key", account_id=account.id)

    assert service.submit_key(again.flow_id, "second-key", "opencode-go").state is FlowState.OK
    assert committed == [ProviderCredentialKind.API_KEY, ProviderCredentialKind.API_KEY]


def test_an_adopted_credential_is_announced_as_a_new_account_once_and_each_re_key_of_it_as_a_sign_in_again(
    tmp_path: Path,
) -> None:
    """The re-key lands in the account the first adoption made, so it adds none; the kind follows what was
    pasted."""
    committed: list[tuple[str, int, bool, ProviderCredentialKind]] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        on_account_committed=lambda account, is_new_account, credential_kind: committed.append(
            (account.lane, account.seq, is_new_account, credential_kind)
        ),
    )

    service.adopt_claude_credentials("sk-ant-api03-" + "A" * 40)
    service.adopt_claude_credentials("sk-ant-oat01-" + "B" * 80)

    assert committed == [
        ("anthropic", 1, True, ProviderCredentialKind.API_KEY),
        ("anthropic", 1, False, ProviderCredentialKind.SUBSCRIPTION),
    ]


@pytest.mark.parametrize(
    ("pasted", "expected"),
    [
        pytest.param("sk-ant-api03-" + "A" * 40, ProviderCredentialKind.API_KEY, id="an API key"),
        pytest.param("sk-ant-oat01-" + "A" * 80, ProviderCredentialKind.SUBSCRIPTION, id="a subscription token"),
        pytest.param(
            "CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-" + "A" * 80,
            ProviderCredentialKind.SUBSCRIPTION,
            id="a subscription token as an env line",
        ),
        pytest.param(
            "ANTHROPIC_API_KEY=sk-ant-api03-" + "A" * 40 + "\nANTHROPIC_BASE_URL=https://proxy.example.com",
            ProviderCredentialKind.API_KEY,
            id="a proxied key",
        ),
    ],
)
def test_a_pasted_claude_credential_is_a_subscription_or_an_api_key_by_what_was_pasted(
    tmp_path: Path, pasted: str, expected: ProviderCredentialKind
) -> None:
    committed: list[ProviderCredentialKind] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        on_account_committed=lambda _account, _is_new_account, credential_kind: committed.append(credential_kind),
    )
    started = service.start("anthropic", "api_key")

    service.submit_key(started.flow_id, pasted)

    assert committed == [expected]


def test_each_sign_in_method_says_what_kind_of_credential_it_leaves() -> None:
    kinds = {(lane.id, method.id): method_credential_kind(method) for lane in LANES for method in lane.methods}

    subscription, api_key = ProviderCredentialKind.SUBSCRIPTION, ProviderCredentialKind.API_KEY
    assert kinds == {
        ("anthropic", "subscription"): subscription,
        ("anthropic", "api_key"): api_key,
        ("anthropic", "setup_token"): subscription,
        ("anthropic", "console"): api_key,
        ("openai", "chatgpt"): subscription,
        ("openai", "device"): subscription,
        ("openai", "api_key"): api_key,
        ("google", "oauth"): subscription,
        ("google", "gcloud"): ProviderCredentialKind.UNKNOWN,
        ("google", "api_key"): api_key,
        ("grok", "cursor"): subscription,
        ("opencode-go", "api_key"): api_key,
        ("openrouter", "api_key"): api_key,
        ("api-key", "api_key"): api_key,
    }


def test_a_failed_re_auth_restarts_nothing(tmp_path: Path) -> None:
    """The account still holds the credential it had, so its chats are working. Restarting
    them would interrupt turns for no reason."""
    verdicts = [SignedIn.YES, SignedIn.NO]
    restarted: list[str] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: verdicts.pop(0),
        restart_bound_agents=restarted.append,
    )
    started = service.start("opencode-go", "api_key")
    service.submit_key(started.flow_id, "good", "opencode-go")
    (account,) = read_index(tmp_path).accounts

    again = service.start("opencode-go", "api_key", account_id=account.id)
    assert service.submit_key(again.flow_id, "bad", "opencode-go").state is FlowState.FAILED

    assert restarted == []


def _agy_account(tmp_path: Path, service: AuthFlowService) -> tuple[str, Path]:
    """A committed google account with a credential file where agy keeps one."""
    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service._spawner = lambda *_a, **_k: process
    started = service.start("google", "oauth")
    service.submit_code(started.flow_id, "4/0Aexample")
    (account,) = read_index(tmp_path).accounts
    token = AntigravityAccountBinding().account_credential_path(tmp_path / ".minds" / "accounts" / account.id)
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("live-token")
    return account.id, token


def test_a_re_auth_leaves_the_live_credential_in_place(tmp_path: Path) -> None:
    """The account keeps working while its owner signs in again; the CLI writes over it."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id, token = _agy_account(tmp_path, service)

    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service._spawner = lambda *_a, **_k: process
    service.start("google", "oauth", account_id=account_id)

    assert token.read_text() == "live-token"


def test_a_re_auth_is_not_decided_by_the_credential_it_replaces(tmp_path: Path) -> None:
    """agy's probe only sees that a credential is there, so it says yes for the old one as well.
    The re-auth stays pending until agy writes a new credential, and then the probe decides."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id, token = _agy_account(tmp_path, service)
    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service._spawner = lambda *_a, **_k: process
    again = service.start("google", "oauth", account_id=account_id)

    assert service.submit_code(again.flow_id, "4/0Aexample").state is FlowState.PENDING

    token.write_text("new-token")
    assert service.poll(again.flow_id).state is FlowState.OK


# a Gemini API key, which the chat app keeps for agy beside the Google sign-in it would replace

_GEMINI_KEY = "AIzaSyD-test-key-2b9d41"


def _gemini_key_file(tmp_path: Path, account_id: str) -> Path:
    return gemini_api_key_path(tmp_path / ".minds" / "accounts" / account_id)


def test_a_gemini_key_paste_writes_a_private_key_file_and_commits(service: AuthFlowService, tmp_path: Path) -> None:
    started = service.start("google", "api_key")
    assert started.shape is FlowShape.PASTE

    status = service.submit_key(started.flow_id, _GEMINI_KEY)

    assert status.state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    assert (account.display, harness_for(account)) == ("Gemini", HarnessType.ANTIGRAVITY)
    key_file = _gemini_key_file(tmp_path, account.id)
    assert key_file.read_text() == f"{_GEMINI_KEY}\n"
    assert key_file.stat().st_mode & 0o777 == 0o600


def test_a_gemini_key_takes_the_place_of_the_google_sign_in_it_is_pasted_over(tmp_path: Path) -> None:
    """The template runs agy on a sign-in whenever an account holds one, so a key left beside it would never be used."""
    restarted: list[str] = []
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        restart_bound_agents=restarted.append,
    )
    account_id, token = _agy_account(tmp_path, service)

    again = service.start("google", "api_key", account_id=account_id)
    status = service.submit_key(again.flow_id, _GEMINI_KEY)

    assert status.state is FlowState.OK
    assert not token.exists()
    assert _gemini_key_file(tmp_path, account_id).read_text() == f"{_GEMINI_KEY}\n"
    # The bound chats restart, which is when an agent's launch reads the key.
    assert restarted == [account_id]


def test_a_rejected_gemini_key_leaves_the_google_sign_in_it_would_have_replaced(tmp_path: Path) -> None:
    verdicts = [SignedIn.YES, SignedIn.NO]
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: verdicts.pop(0))
    account_id, token = _agy_account(tmp_path, service)

    again = service.start("google", "api_key", account_id=account_id)
    status = service.submit_key(again.flow_id, _GEMINI_KEY)

    assert status.state is FlowState.FAILED
    assert status.detail == "Gemini did not accept that key."
    assert token.read_text() == "live-token"
    assert not _gemini_key_file(tmp_path, account_id).exists()


def test_a_rejected_gemini_key_leaves_the_key_it_would_have_replaced(tmp_path: Path) -> None:
    verdicts = [SignedIn.YES, SignedIn.NO]
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: verdicts.pop(0))
    account_id = _key_sign_in(service, "google", _GEMINI_KEY)
    key_file = _gemini_key_file(tmp_path, account_id)
    accepted = key_file.read_bytes()

    again = service.start("google", "api_key", account_id=account_id)
    assert service.submit_key(again.flow_id, "AIzaSyD-rejected").state is FlowState.FAILED

    assert key_file.read_bytes() == accepted
    assert key_file.stat().st_mode & 0o777 == 0o600
    assert not AntigravityAccountBinding().account_credential_path(key_file.parent).exists()


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param("AIzaSyD test", id="space"),
        pytest.param("AIzaSyD\ttest", id="tab"),
        pytest.param("AIzaSyD\ntest", id="newline"),
        pytest.param("AIzaSyD-t\u00e9st", id="non-ascii"),
        # What the route hands over for a field of blanks, which it strips.
        pytest.param("", id="empty"),
    ],
)
def test_a_malformed_gemini_key_is_refused_before_anything_is_written(
    service: AuthFlowService, tmp_path: Path, malformed: str
) -> None:
    """It would become an environment variable and an HTTP header, neither of which can carry it. The flow
    stays open, so the field can be corrected and sent again."""
    started = service.start("google", "api_key")

    with pytest.raises(FlowError, match="not a Gemini API key"):
        service.submit_key(started.flow_id, malformed)

    (folder,) = (tmp_path / ".minds" / "accounts").glob("*/")
    assert not gemini_api_key_path(folder).exists()
    assert read_index(tmp_path).accounts == ()
    assert service.poll(started.flow_id).state is FlowState.PENDING
    assert service.submit_key(started.flow_id, _GEMINI_KEY).state is FlowState.OK


def test_a_gemini_key_paste_kept_when_the_probe_cannot_run(tmp_path: Path) -> None:
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.UNKNOWN)
    started = service.start("google", "api_key")

    status = service.submit_key(started.flow_id, _GEMINI_KEY)

    assert status.state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    assert _gemini_key_file(tmp_path, account.id).read_text() == f"{_GEMINI_KEY}\n"


_GEMINI_ENDPOINT = "http://127.0.0.1:4000"
_GEMINI_KEY_BEHIND_A_PROXY = f"GEMINI_API_KEY={_GEMINI_KEY}\nGOOGLE_GEMINI_BASE_URL={_GEMINI_ENDPOINT}/\n"


@pytest.mark.parametrize(
    "pasted",
    [
        pytest.param(_GEMINI_KEY_BEHIND_A_PROXY, id="lines"),
        # The field is a single-line input: a browser turns the paste's line breaks into spaces.
        pytest.param(" ".join(_GEMINI_KEY_BEHIND_A_PROXY.split()), id="joined-by-the-field"),
    ],
)
def test_a_gemini_paste_naming_an_endpoint_writes_the_key_and_the_endpoint(
    service: AuthFlowService, tmp_path: Path, pasted: str
) -> None:
    """How a key behind a proxy arrives: env-file lines in the field a bare key goes in."""
    started = service.start("google", "api_key")

    status = service.submit_key(started.flow_id, pasted)

    assert status.state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    key_file = _gemini_key_file(tmp_path, account.id)
    assert key_file.read_text() == f"{_GEMINI_KEY}\n"
    endpoint_file = gemini_base_url_path(key_file.parent)
    assert endpoint_file.read_text() == f"{_GEMINI_ENDPOINT}\n"
    assert endpoint_file.stat().st_mode & 0o777 == 0o600


def test_a_bare_gemini_key_pasted_over_one_behind_a_proxy_goes_to_google(tmp_path: Path) -> None:
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id = _key_sign_in(service, "google", _GEMINI_KEY_BEHIND_A_PROXY)
    endpoint_file = gemini_base_url_path(_gemini_key_file(tmp_path, account_id).parent)
    assert endpoint_file.exists()

    again = service.start("google", "api_key", account_id=account_id)
    assert service.submit_key(again.flow_id, "AIzaSyD-googles-own").state is FlowState.OK

    assert not endpoint_file.exists()
    assert _gemini_key_file(tmp_path, account_id).read_text() == "AIzaSyD-googles-own\n"


def test_a_rejected_gemini_key_leaves_the_endpoint_of_the_key_it_would_have_replaced(tmp_path: Path) -> None:
    verdicts = [SignedIn.YES, SignedIn.NO]
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: verdicts.pop(0))
    account_id = _key_sign_in(service, "google", _GEMINI_KEY_BEHIND_A_PROXY)
    key_file = _gemini_key_file(tmp_path, account_id)

    again = service.start("google", "api_key", account_id=account_id)
    assert service.submit_key(again.flow_id, "AIzaSyD-rejected").state is FlowState.FAILED

    assert key_file.read_text() == f"{_GEMINI_KEY}\n"
    assert gemini_base_url_path(key_file.parent).read_text() == f"{_GEMINI_ENDPOINT}\n"


@pytest.mark.parametrize(
    ("malformed", "message"),
    [
        pytest.param(f"GOOGLE_GEMINI_BASE_URL={_GEMINI_ENDPOINT}", "Paste a Gemini API key", id="endpoint-alone"),
        pytest.param(f"GEMINI_API_KEY={_GEMINI_KEY}\nGOOGLE_API_KEY=x", "Paste a Gemini API key", id="other-name"),
        pytest.param("GEMINI_API_KEY=", "Paste a Gemini API key", id="empty-key"),
        pytest.param(
            f"GEMINI_API_KEY={_GEMINI_KEY}\nGOOGLE_GEMINI_BASE_URL=127.0.0.1:4000",
            "not an http or https address",
            id="endpoint-without-a-scheme",
        ),
        pytest.param(
            f"GEMINI_API_KEY={_GEMINI_KEY}\nGOOGLE_GEMINI_BASE_URL=http://127.0.0.1:port",
            "not an http or https address",
            id="endpoint-with-a-bad-port",
        ),
        pytest.param(
            f"GEMINI_API_KEY={_GEMINI_KEY}\nGOOGLE_GEMINI_BASE_URL=http:///gemini",
            "not an http or https address",
            id="endpoint-without-a-host",
        ),
    ],
)
def test_malformed_gemini_credential_lines_are_refused_before_anything_is_written(
    service: AuthFlowService, tmp_path: Path, malformed: str, message: str
) -> None:
    started = service.start("google", "api_key")

    with pytest.raises(FlowError, match=message):
        service.submit_key(started.flow_id, malformed)

    (folder,) = (tmp_path / ".minds" / "accounts").glob("*/")
    assert not gemini_api_key_path(folder).exists()
    assert not gemini_base_url_path(folder).exists()
    assert read_index(tmp_path).accounts == ()


def test_a_malformed_gemini_key_leaves_a_live_accounts_credential_files_untouched(tmp_path: Path) -> None:
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id = _key_sign_in(service, "google", _GEMINI_KEY)
    key_file = _gemini_key_file(tmp_path, account_id)
    os.utime(key_file, ns=(1_000_000_000, 1_000_000_000))
    before = key_file.stat()

    again = service.start("google", "api_key", account_id=account_id)
    with pytest.raises(FlowError, match="not a Gemini API key"):
        service.submit_key(again.flow_id, "AIzaSyD malformed")

    after = key_file.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert not AntigravityAccountBinding().account_credential_path(key_file.parent).exists()


def _write_kept_model_list(account_dir: Path) -> Path:
    path = agy_model_list_path(account_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    return path


def test_a_gemini_key_paste_drops_the_model_list_kept_for_the_previous_credential(tmp_path: Path) -> None:
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id, token = _agy_account(tmp_path, service)
    model_list = _write_kept_model_list(token.parents[2])

    again = service.start("google", "api_key", account_id=account_id)
    assert service.submit_key(again.flow_id, _GEMINI_KEY).state is FlowState.OK

    assert not model_list.exists()


def test_a_google_sign_in_takes_the_place_of_a_gemini_key(tmp_path: Path) -> None:
    """The key would otherwise sit unused in the folder, outranked by the sign-in."""
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id = _key_sign_in(service, "google", _GEMINI_KEY_BEHIND_A_PROXY)
    key_file = _gemini_key_file(tmp_path, account_id)
    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service._spawner = lambda *_a, **_k: process
    again = service.start("google", "oauth", account_id=account_id)

    # Until agy writes its token the account still holds only the key, so the sign-in has not landed.
    assert service.submit_code(again.flow_id, "4/0Aexample").state is FlowState.PENDING
    assert key_file.exists()

    token = AntigravityAccountBinding().account_credential_path(key_file.parent)
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("new-token")
    model_list = _write_kept_model_list(key_file.parent)
    assert service.poll(again.flow_id).state is FlowState.OK

    assert not key_file.exists()
    assert not gemini_base_url_path(key_file.parent).exists()
    assert token.read_text() == "new-token"
    # The list kept for the key is not the sign-in's.
    assert not model_list.exists()


def _finished_claude(output: str, exitstatus: int | None) -> FakePexpectProcess:
    process = FakePexpectProcess(
        [(0, f"Browser didn't open? Use the url below\r\n{_CLAUDE_MANUAL_URL}")],
        drain_chunks=[output],
        exitstatus=exitstatus,
    )
    process.exit()
    return process


@pytest.mark.parametrize(
    ("output", "exitstatus", "probe_answer", "state", "is_probed"),
    [
        pytest.param("Login successful.\r\n", 0, SignedIn.NO, FlowState.OK, False, id="success-line-and-clean-exit"),
        pytest.param("", 0, SignedIn.YES, FlowState.OK, True, id="clean-exit-reworded-probe-confirms"),
        pytest.param("", 0, SignedIn.NO, FlowState.FAILED, True, id="clean-exit-reworded-probe-refuses"),
        pytest.param("Login successful.\r\n", 1, SignedIn.YES, FlowState.FAILED, False, id="line-then-an-error-exit"),
        pytest.param("Login successful.\r\n", None, SignedIn.YES, FlowState.FAILED, False, id="killed"),
    ],
)
def test_claude_decides_its_own_sign_in(
    tmp_path: Path, output: str, exitstatus: int | None, probe_answer: SignedIn, state: FlowState, is_probed: bool
) -> None:
    """The CLI's exit decides. The probe, which would also answer yes for the credential a re-auth
    replaces, is asked only about a clean exit whose success line did not match its wording."""
    probed: list[HarnessType] = []

    def probe(harness: HarnessType, _path: Path) -> SignedIn:
        probed.append(harness)
        return probe_answer

    process = _finished_claude(output, exitstatus)
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=probe,
    )
    started = service.start("anthropic", "subscription")

    assert service.poll(started.flow_id).state is state
    assert (probed != []) is is_probed


def test_a_browser_re_auth_takes_away_the_env_credential_that_would_outrank_it(tmp_path: Path) -> None:
    """claude ranks a key or token in the settings env above what `claude auth login` writes, so one
    left behind would keep every chat on the old credential after "Signed in again"."""
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: _finished_claude("Login successful.\r\n", 0),
        probe=lambda *_a: SignedIn.YES,
    )
    pasted = service.start("anthropic", "api_key")
    service.submit_key(pasted.flow_id, "sk-ant-old", None)
    (account,) = read_index(tmp_path).accounts
    settings_path = tmp_path / ".minds" / "accounts" / account.id / "settings.json"
    settings = json.loads(settings_path.read_text())
    settings["env"]["DISABLE_TELEMETRY"] = "1"
    settings_path.write_text(json.dumps(settings))

    again = service.start("anthropic", "subscription", account_id=account.id)

    assert service.poll(again.flow_id).state is FlowState.OK
    assert json.loads(settings_path.read_text())["env"] == {"DISABLE_TELEMETRY": "1"}


def test_a_claude_sign_in_still_running_waits(tmp_path: Path) -> None:
    process = FakePexpectProcess(
        [(0, f"Browser didn't open? Use the url below\r\n{_CLAUDE_MANUAL_URL}")],
        drain_chunks=["Login successful.\r\n"],
    )
    service = AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: SignedIn.YES,
    )
    started = service.start("anthropic", "subscription")

    assert service.poll(started.flow_id).state is FlowState.PENDING


def test_an_abandoned_re_auth_leaves_the_credential_as_it_was(tmp_path: Path) -> None:
    service = AuthFlowService.create(home=tmp_path, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)
    account_id, token = _agy_account(tmp_path, service)

    process = FakePexpectProcess([(0, f"Visit {_AGY_URL}")], drain_chunks=[f"Visit {_AGY_URL}\r\n"])
    service._spawner = lambda *_a, **_k: process
    again = service.start("google", "oauth", account_id=account_id)
    service.abort(again.flow_id)

    assert token.read_text() == "live-token"


# What `claude auth login` prints for a person to open by hand: its callback is Anthropic's own page.
_CLAUDE_MANUAL_URL = (
    "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e"
    "&response_type=code&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback"
    "&scope=user%3Ainference&code_challenge=abc&code_challenge_method=S256&state=manual-state"
)
# What it hands `$BROWSER`: the same sign-in, called back on its own loopback listener.
_CLAUDE_RELAY_URL = (
    "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e"
    "&response_type=code&redirect_uri=http%3A%2F%2Flocalhost%3A54871%2Fcallback"
    "&scope=user%3Ainference&code_challenge=abc&code_challenge_method=S256&state=relay-state"
)


def _claude_flow_service(
    tmp_path: Path,
    process: FakePexpectProcess,
    relay_url: str | None,
    fetched: list[tuple[int, str]],
    on_callback: Callable[[], None] = lambda: None,
) -> AuthFlowService:
    """A service whose fake `claude` runs `$BROWSER` with `relay_url`, as the real one does.

    `on_callback` is what the CLI does when the relayed callback reaches its listener. The clock
    moves ten seconds each time it is read, so a flow still pending after the callback is reported
    as such within a few polls rather than after the real wait.
    """

    def spawner(*_args: object, env: dict[str, str], **_kwargs: object) -> FakePexpectProcess:
        if relay_url is not None:
            Path(env["MINDS_SIGNIN_URL_FILE"]).write_text(relay_url + "\n")
        return process

    def fetch(port: int, path_and_query: str) -> None:
        fetched.append((port, path_and_query))
        on_callback()

    ticks = itertools.count(start=0.0, step=10.0)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    return AuthFlowService.create(
        home=tmp_path,
        work_dir=work_dir,
        spawner=spawner,
        probe=lambda *_a: SignedIn.YES,
        fetch_callback=fetch,
        clock=lambda: next(ticks),
    )


def _claude_process() -> FakePexpectProcess:
    return FakePexpectProcess([(0, f"Browser didn't open? Use the url below\r\n{_CLAUDE_MANUAL_URL}")])


def test_a_claude_sign_in_offers_the_page_its_cli_opened_for_relaying(tmp_path: Path) -> None:
    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_RELAY_URL, [])

    started = service.start("anthropic", "subscription")

    assert started.url == _CLAUDE_MANUAL_URL
    assert started.relay_url == _CLAUDE_RELAY_URL


def test_a_claude_sign_in_whose_cli_opened_nothing_offers_no_relay(tmp_path: Path) -> None:
    service = _claude_flow_service(tmp_path, _claude_process(), None, [])

    started = service.start("anthropic", "subscription")

    assert started.url == _CLAUDE_MANUAL_URL
    assert started.relay_url is None


def test_a_page_whose_callback_is_not_loopback_is_not_offered_for_relaying(tmp_path: Path) -> None:
    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_MANUAL_URL, [])

    assert service.start("anthropic", "subscription").relay_url is None


def test_the_callback_is_replayed_against_the_port_the_sign_in_named_and_answered_with_the_verdict(
    tmp_path: Path,
) -> None:
    fetched: list[tuple[int, str]] = []
    process = _claude_process()

    def sign_in() -> None:
        process.print_output("Login successful.\r\n")
        process.exit(0)

    service = _claude_flow_service(tmp_path, process, _CLAUDE_RELAY_URL, fetched, on_callback=sign_in)
    started = service.start("anthropic", "subscription")

    status = service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")

    assert fetched == [(54871, "/callback?code=the-code&state=relay-state")]
    assert status.state is FlowState.OK
    assert status.account_id is not None


def test_a_callback_carrying_a_denial_is_answered_with_why_the_sign_in_failed(tmp_path: Path) -> None:
    process = _claude_process()

    def deny() -> None:
        process.print_output("Login failed: No authorization code received\r\n")
        process.exit(1)

    service = _claude_flow_service(tmp_path, process, _CLAUDE_RELAY_URL, [], on_callback=deny)
    started = service.start("anthropic", "subscription")

    status = service.relay_callback(started.flow_id, "/callback?error=access_denied&state=relay-state")

    assert status.state is FlowState.FAILED
    assert status.detail == "Access wasn't approved on Claude's page."


def test_a_failure_line_the_lane_only_echoes_names_the_provider_with_its_words_behind_the_details(
    tmp_path: Path,
) -> None:
    process = _claude_process()

    def refuse() -> None:
        process.print_output("Login failed: the callback did not match\r\n")
        process.exit(1)

    service = _claude_flow_service(tmp_path, process, _CLAUDE_RELAY_URL, [], on_callback=refuse)
    started = service.start("anthropic", "subscription")

    status = service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")

    assert status.state is FlowState.FAILED
    assert status.detail == "Anthropic didn't accept that sign-in. If it fails again, use a different provider."
    assert status.details == "the callback did not match"
    # A later poll of the settled flow says the same.
    assert service.poll(started.flow_id).details == "the callback did not match"


def test_a_callback_the_cli_does_not_take_is_answered_with_how_the_flow_stands(tmp_path: Path) -> None:
    def unreachable() -> None:
        raise RelayCallbackError("the sign-in did not answer (ConnectTimeout)")

    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_RELAY_URL, [], on_callback=unreachable)
    started = service.start("anthropic", "subscription")

    status = service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")

    assert status.state is FlowState.PENDING


def test_a_relayed_callback_gives_the_flow_the_short_verdict_deadline(tmp_path: Path) -> None:
    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_RELAY_URL, [])
    started = service.start("anthropic", "subscription")

    status = service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")

    assert status.state is FlowState.PENDING
    session = service._session
    assert session is not None and session.timer is not None
    assert session.timer.interval == 120.0
    service.abort(started.flow_id)


@pytest.mark.parametrize(
    "path_and_query",
    [
        pytest.param("/callback?code=the-code&state=someone-elses", id="wrong-state"),
        pytest.param("/callback?code=the-code", id="no-state"),
        pytest.param("/elsewhere?code=the-code&state=relay-state", id="wrong-path"),
        pytest.param("//evil.example/callback?state=relay-state", id="another-host"),
        pytest.param("http://127.0.0.1:22/?state=relay-state", id="absolute-url"),
    ],
)
def test_a_first_request_that_is_not_this_sign_ins_callback_is_refused(tmp_path: Path, path_and_query: str) -> None:
    fetched: list[tuple[int, str]] = []
    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_RELAY_URL, fetched)
    started = service.start("anthropic", "subscription")

    with pytest.raises(FlowError):
        service.relay_callback(started.flow_id, path_and_query)

    assert fetched == []


def test_the_callback_is_taken_only_once(tmp_path: Path) -> None:
    fetched: list[tuple[int, str]] = []
    service = _claude_flow_service(tmp_path, _claude_process(), _CLAUDE_RELAY_URL, fetched)
    started = service.start("anthropic", "subscription")

    service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")
    with pytest.raises(FlowError, match="already been handled"):
        service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")

    assert fetched == [(54871, "/callback?code=the-code&state=relay-state")]


def test_a_sign_in_without_a_relay_takes_no_callback(tmp_path: Path) -> None:
    service = _claude_flow_service(tmp_path, _claude_process(), None, [])
    started = service.start("anthropic", "subscription")

    with pytest.raises(FlowError):
        service.relay_callback(started.flow_id, "/callback?code=the-code&state=relay-state")


def test_the_sign_in_url_file_goes_with_the_flow(tmp_path: Path) -> None:
    url_files: list[Path] = []

    def spawner(*_args: object, env: dict[str, str], **_kwargs: object) -> FakePexpectProcess:
        url_files.append(Path(env["MINDS_SIGNIN_URL_FILE"]))
        url_files[0].write_text(_CLAUDE_RELAY_URL + "\n")
        return _claude_process()

    work_dir = tmp_path / "work"
    work_dir.mkdir()
    service = AuthFlowService.create(home=tmp_path, work_dir=work_dir, spawner=spawner, probe=lambda *_a: SignedIn.YES)
    started = service.start("anthropic", "subscription")
    assert url_files[0].exists()

    service.abort(started.flow_id)

    assert not url_files[0].parent.exists()


def test_the_cli_is_given_the_browser_shim(tmp_path: Path) -> None:
    browsers: list[str] = []

    def spawner(*_args: object, env: dict[str, str], **_kwargs: object) -> FakePexpectProcess:
        browsers.append(env["BROWSER"])
        return _claude_process()

    work_dir = tmp_path / "work"
    work_dir.mkdir()
    service = AuthFlowService.create(home=tmp_path, work_dir=work_dir, spawner=spawner, probe=lambda *_a: SignedIn.YES)

    service.start("anthropic", "console")

    assert browsers == [str(work_dir / "system" / "scripts" / "minds_browser_shim")]


def test_no_agy_a_google_sign_in_runs_can_update_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Left to itself, both the sign-in's bare `agy` and the `agy models` probe after it spawn a
    background updater that swaps the image's pinned binary for the latest release, under every
    agent from then on. So each one has to be spawned with the updater turned off."""
    env_log = tmp_path / "agy-auto-update.log"
    argv_log = put_stand_in_cli_on_path(
        tmp_path,
        "agy",
        f'''printf '%s\\n' "${{AGY_CLI_DISABLE_AUTO_UPDATE:-unset}}" >> "{env_log}"
if [ "$1" = models ]; then echo gemini-3.7-flash-high; exit 0; fi
echo 'Select login method:'
read -r _choice
printf 'Visit %s\\n' '{_AGY_URL}'
read -r _code
exec sleep 60''',
        monkeypatch,
    )
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    service = AuthFlowService.create(home=tmp_path, work_dir=work_dir)

    started = service.start("google", "oauth")
    assert started.url == _AGY_URL
    assert service.submit_code(started.flow_id, "4/0Aexample").state is FlowState.OK

    assert argv_log.read_text().splitlines() == ["", "models"]
    assert env_log.read_text().splitlines() == ["true", "true"]
