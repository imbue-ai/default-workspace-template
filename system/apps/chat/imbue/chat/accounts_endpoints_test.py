"""Request-level tests for the provider routes.

Seven routes composed hand-written dicts, against a hand-written TypeScript interface, with
no codegen and no schema between them: renaming a key passes the type checker, the linter and
both test suites while every row in the chooser renders `undefined`. These assertions are
about the WIRE -- the key sets and the status codes -- which is the part nothing else pins.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from workspace_layout.testing import FakeShell

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import index_path
from imbue.chat.accounts import mint_account_dir
from imbue.chat.accounts import read_index
from imbue.chat.agent_manager import AgentManager
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.client_activity import report_provider_connected
from imbue.chat.harnesses.antigravity.account_binding import write_gemini_api_key
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.codex.model import codex_model_options_path
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.signed_in import SignedIn
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.server import create_application
from imbue.chat.state import ChatAppState
from imbue.chat.testing import FakePexpectProcess
from imbue.chat.testing import build_test_state
from imbue.chat.testing import wait_until_true
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.mngr_codex.app_server_client import CodexModel
from imbue.mngr_codex.app_server_client import ReasoningEffortOption


@contextmanager
def _client(auth_flows: AuthFlowService | None = None) -> Generator[FlaskClient, None, None]:
    yield create_application(build_test_state(auth_flows=auth_flows)).test_client()


@contextmanager
def _client_for(state: ChatAppState) -> Generator[FlaskClient, None, None]:
    yield create_application(state).test_client()


def _signed_in_service(tmp_path: Path) -> AuthFlowService:
    """A service that writes where the ROUTES read.

    Both sides must resolve the same store. The routes pass no home, so they resolve
    `MINDS_ACCOUNTS_ROOT` -- which conftest points at a per-test directory -- and a service
    built with an explicit home would quietly write somewhere else, leaving every listing
    empty for reasons that look like a serialization bug.
    """
    return AuthFlowService.create(home=None, work_dir=tmp_path / "work", probe=lambda *_a: SignedIn.YES)


# the shapes the client reads


def test_lanes_carry_every_key_the_chooser_reads() -> None:
    with _client() as client:
        response = client.get("/api/lanes")
    assert response.status_code == 200
    lanes = response.get_json()["lanes"]
    assert lanes, "the chooser renders nothing without lanes"
    for lane in lanes:
        # `harness_label` rides alongside `harness`: the id is what the frontend switches on and
        # the label is what the sign-in header shows ("Runs on Claude Code").
        assert set(lane) == {
            "id",
            "provider_name",
            "subtitle",
            "harness",
            "harness_label",
            "methods",
            "key_providers",
        }
        assert lane["harness_label"], "the sign-in header has nothing to name the harness with"
        for method in lane["methods"]:
            assert set(method) == {
                "id",
                "label",
                "description",
                "signup_url",
                "key_hint",
                "note",
                "shape",
                "is_primary",
            }
        for key_provider in lane["key_providers"]:
            assert set(key_provider) == {"provider_id", "display", "env_var", "hint"}


def test_exactly_one_method_per_lane_is_primary() -> None:
    """The chooser opens the primary directly and files the rest under "other ways"."""
    with _client() as client:
        lanes = client.get("/api/lanes").get_json()["lanes"]
    for lane in lanes:
        assert [m["is_primary"] for m in lane["methods"]].count(True) == 1


def test_a_key_paste_says_what_a_key_looks_like_and_no_other_method_does() -> None:
    with _client() as client:
        lanes = client.get("/api/lanes").get_json()["lanes"]
    hints = {(lane["id"], method["id"]): method["key_hint"] for lane in lanes for method in lane["methods"]}
    assert hints[("google", "api_key")] == "AIza... or AQ..."
    assert hints[("anthropic", "api_key")] == "sk-ant-..."
    assert hints[("google", "oauth")] == ""
    assert hints[("openai", "chatgpt")] == ""


def test_accounts_carry_every_key_the_picker_reads() -> None:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        response = client.get("/api/accounts")
    assert response.status_code == 200
    payload = response.get_json()
    assert set(payload) == {"accounts", "mru", "default", "is_first_run_provider_step_pending"}
    (row,) = payload["accounts"]
    # `label` is the composed string for anything showing one; `provider` / `harness_label` /
    # `seq` are its parts, which the combo card renders at different sizes on one row.
    assert set(row) == {
        "id",
        "lane",
        "harness",
        "provider",
        "harness_label",
        "seq",
        "name",
        "label",
        "reauth_method",
        "signed_in_at",
    }
    assert row["provider"] == "Anthropic"
    assert row["harness_label"] == "Claude Code"
    assert row["label"] == "Anthropic (Claude Code)"
    assert payload["mru"] == account_id
    assert payload["default"] is None


def test_pinning_and_unpinning_the_default_through_the_row_route() -> None:
    first_id, _ = mint_account_dir()
    commit_account(first_id, "anthropic", "Anthropic")
    second_id, _ = mint_account_dir()
    commit_account(second_id, "google", "Gemini")
    with _client() as client:
        assert client.patch(f"/api/accounts/{first_id}", json={"is_default": True}).status_code == 200
        assert client.get("/api/accounts").get_json()["default"] == first_id
        # The mru is the newest sign-in; the pin stands over it.
        assert client.get("/api/accounts").get_json()["mru"] == second_id
        assert client.patch(f"/api/accounts/{first_id}", json={"is_default": False}).status_code == 200
        assert client.get("/api/accounts").get_json()["default"] is None


def test_a_non_boolean_is_default_is_refused() -> None:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        response = client.patch(f"/api/accounts/{account_id}", json={"is_default": "yes"})
    assert response.status_code == 400
    assert read_index().default_account is None


def test_a_patch_that_says_nothing_is_refused() -> None:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        response = client.patch(f"/api/accounts/{account_id}", json={})
    assert response.status_code == 400


def test_pinning_an_unknown_account_is_a_404() -> None:
    with _client() as client:
        response = client.patch("/api/accounts/nope", json={"is_default": True})
    assert response.status_code == 404


def test_accounts_are_numbered_by_what_the_label_says() -> None:
    """Two lanes run on pi and can both mint an OpenRouter account; numbering by lane gives
    two rows reading "OpenRouter (Pi)" with nothing between them."""
    for lane in ("openrouter", "api-key"):
        account_id, _ = mint_account_dir()
        commit_account(account_id, lane, "OpenRouter")
    with _client() as client:
        labels = [row["label"] for row in client.get("/api/accounts").get_json()["accounts"]]
    assert labels == ["OpenRouter (Pi)", "OpenRouter 2 (Pi)"]


def test_the_number_rides_the_provider_span_the_row_actually_draws() -> None:
    """Every surface renders an account as two spans -- the provider, then the harness. A
    number living only in the composed `label` is a number nothing draws, which is how two
    "Anthropic (Claude Code)" rows ended up indistinguishable on screen."""
    for _ in range(2):
        account_id, _unused = mint_account_dir()
        commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        rows = client.get("/api/accounts").get_json()["accounts"]
    assert [row["provider"] for row in rows] == ["Anthropic", "Anthropic 2"]


def test_a_renamed_account_is_shown_and_numbered_under_its_new_name() -> None:
    first, _unused = mint_account_dir()
    commit_account(first, "anthropic", "Anthropic")
    second, _unused2 = mint_account_dir()
    commit_account(second, "anthropic", "Anthropic")
    with _client() as client:
        assert client.patch(f"/api/accounts/{first}", json={"name": "Work"}).status_code == 200
        rows = client.get("/api/accounts").get_json()["accounts"]
    # The rename takes the first row out of the "Anthropic" run, so the one left is no longer
    # a duplicate and loses the number it only had because of the row now called "Work".
    assert [(row["provider"], row["name"]) for row in rows] == [("Work", "Work"), ("Anthropic", "")]


def test_clearing_a_name_puts_the_provider_back() -> None:
    account_id, _unused = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        client.patch(f"/api/accounts/{account_id}", json={"name": "Work"})
        assert client.patch(f"/api/accounts/{account_id}", json={"name": ""}).status_code == 200
        (row,) = client.get("/api/accounts").get_json()["accounts"]
    assert row["provider"] == "Anthropic"


def test_renaming_an_account_that_is_not_there_is_a_404() -> None:
    with _client() as client:
        response = client.patch("/api/accounts/nope", json={"name": "Work"})
    assert response.status_code == 404


def test_a_name_longer_than_a_row_can_show_is_refused() -> None:
    account_id, _unused = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        response = client.patch(f"/api/accounts/{account_id}", json={"name": "x" * 200})
    assert response.status_code == 400


# the status codes the client branches on


def test_an_unknown_lane_is_a_404_with_a_clean_message() -> None:
    with _client() as client:
        response = client.post("/api/accounts", json={"lane_id": "bogus", "method_id": "x"})
    assert response.status_code == 404
    detail = response.get_json()["detail"]
    assert "bogus" in detail
    # `AccountError` must not subclass KeyError, whose `__str__` is `repr(args[0])`: a message
    # written for a person would arrive wrapped in its own quotes.
    assert not detail.startswith("'"), f"the message is double-quoted: {detail}"


def test_re_authenticating_an_unknown_account_is_a_404_not_a_500(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        response = client.post(
            "/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key", "account_id": "nope"}
        )
    assert response.status_code == 404


def test_an_account_id_that_is_a_path_is_refused(tmp_path: Path) -> None:
    """The id is joined onto a path and the resolved directory is what failure paths remove."""
    with _client(_signed_in_service(tmp_path)) as client:
        for hostile in ("../..", "/home/user/workspace"):
            response = client.post(
                "/api/accounts",
                json={"lane_id": "opencode-go", "method_id": "api_key", "account_id": hostile},
            )
            assert response.status_code == 404, hostile


def test_deleting_an_unknown_account_is_a_404() -> None:
    with _client() as client:
        assert client.delete("/api/accounts/nope").status_code == 404


# one full paste round trip through the routes


def test_a_key_paste_mints_an_account_and_lists_it(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        started = client.post("/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key"})
        assert started.status_code == 200
        assert started.get_json()["shape"] == "paste"
        flow_id = started.get_json()["flow_id"]

        submitted = client.post(f"/api/accounts/flow/{flow_id}", json={"api_key": "sk-test"})
        assert submitted.status_code == 200
        assert submitted.get_json()["state"] == "ok"

        (row,) = client.get("/api/accounts").get_json()["accounts"]

    assert row["label"] == "Opencode Go (Pi)"
    assert row["harness"] == "pi-coding"
    assert len(read_index().accounts) == 1


def _known_agent_manager(tmp_path: Path) -> AgentManager:
    """An agent manager over chats under ``tmp_path`` whose agent list is already known."""
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    agent_manager.note_agent_list_known()
    return agent_manager


def _paste_key(client: FlaskClient, lane_id: str, api_key: str) -> str:
    started = client.post("/api/accounts", json={"lane_id": lane_id, "method_id": "api_key"})
    submitted = client.post(f"/api/accounts/flow/{started.get_json()['flow_id']}", json={"api_key": api_key})
    assert submitted.get_json()["state"] == "ok"
    return submitted.get_json()["account_id"]


def test_the_first_account_connected_while_the_first_runs_provider_page_is_owed_is_listed_as_the_default(
    tmp_path: Path,
) -> None:
    agent_manager = _known_agent_manager(tmp_path)
    service = AuthFlowService.create(
        home=None,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        is_first_run_provider_step_pending=agent_manager.is_first_run_provider_step_pending,
    )
    with _client_for(build_test_state(agent_manager=agent_manager, auth_flows=service)) as client:
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        assert client.post("/api/first-run/provider-step/shown").status_code == 200

        first = _paste_key(client, "anthropic", "sk-ant-xyz")
        second = _paste_key(client, "openai", "sk-openai-123")
        listed = client.get("/api/accounts").get_json()

    assert listed["is_first_run_provider_step_pending"] is True
    assert listed["default"] == first
    assert listed["mru"] == second


def test_a_provider_connected_on_the_first_runs_provider_page_leaves_it_up_until_the_owner_leaves_it(
    tmp_path: Path,
) -> None:
    agent_manager = _known_agent_manager(tmp_path)
    with _client_for(build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path))) as client:
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        assert client.get("/api/first-run/provider-step").get_json() == {"is_pending": True}
        assert client.post("/api/first-run/provider-step/shown").status_code == 200

        _paste_key(client, "opencode-go", "sk-opencode-go")

        assert client.get("/api/first-run/provider-step").get_json() == {"is_pending": True}
        assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is True


def test_a_provider_connected_before_the_first_runs_provider_page_was_shown_ends_the_step_for_every_device(
    tmp_path: Path,
) -> None:
    """An agent signs a provider in before the owner has seen the provider page: no device is shown the page."""
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path))
    agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
    with _client_for(state) as agent:
        _paste_key(agent, "opencode-go", "sk-opencode-go")
    assert agent_manager.is_first_run_provider_step_pending() is True

    with _client_for(state) as first_device:
        assert first_device.get("/api/first-run/provider-step").get_json() == {"is_pending": False}
    with _client_for(state) as second_device:
        assert second_device.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is False
        assert second_device.post("/api/first-run/provider-step/shown").status_code == 200
        assert second_device.get("/api/first-run/provider-step").get_json() == {"is_pending": False}
    assert agent_manager.is_first_run_provider_step_pending() is False


def test_the_first_runs_provider_page_reporting_itself_shown_after_a_provider_was_connected_ends_the_step(
    tmp_path: Path,
) -> None:
    """The page's report that it is shown can arrive before its read of the accounts: a provider connected before
    either ends the step all the same, and no page is reported shown."""
    shell = FakeShell()
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path), shell=shell)
    agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
    with _client_for(state) as client:
        _paste_key(client, "opencode-go", "sk-opencode-go")
        assert client.post("/api/first-run/provider-step/shown?client_id=client-1").status_code == 200

        assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is False
    assert agent_manager.is_first_run_provider_step_pending() is False
    assert shell.provider_activities == []


def _reporting_service(tmp_path: Path, shell: FakeShell) -> AuthFlowService:
    """A signed-in service wired to report each committed account to ``shell``, as the production state wires it."""
    return AuthFlowService.create(
        home=None,
        work_dir=tmp_path / "work",
        probe=lambda *_a: SignedIn.YES,
        on_account_committed=lambda account, is_new_account, credential_kind: report_provider_connected(
            shell, account.lane, is_new_account, account.seq, credential_kind
        ),
    )


def _provider_reports(shell: FakeShell, count: int) -> list[dict[str, object]]:
    """The provider reports the shell was sent, once ``count`` have arrived (each goes out on its own thread)."""
    wait_until_true(lambda: len(shell.provider_activities) >= count, 5.0, f"{count} provider reports")
    return [report.model_dump(mode="json", exclude_defaults=True) for report in shell.provider_activities]


def test_a_sign_in_a_sign_in_again_and_a_removal_are_each_reported_to_the_shell_by_lane_and_count(
    tmp_path: Path,
) -> None:
    shell = FakeShell()
    with _client_for(build_test_state(auth_flows=_reporting_service(tmp_path, shell), shell=shell)) as client:
        first = _paste_key(client, "opencode-go", "sk-first")
        assert _provider_reports(shell, 1) == [
            {
                "kind": "provider_connected",
                "lane": "opencode-go",
                "is_new_account": True,
                "account_count": 1,
                "account_seq": 1,
                "credential_kind": "api_key",
            }
        ]
        _paste_key(client, "anthropic", "sk-ant-second")
        again = client.post(
            "/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key", "account_id": first}
        )
        client.post(f"/api/accounts/flow/{again.get_json()['flow_id']}", json={"api_key": "sk-first-again"})
        assert _provider_reports(shell, 3)[1:] == [
            {
                "kind": "provider_connected",
                "lane": "anthropic",
                "is_new_account": True,
                "account_count": 2,
                "account_seq": 1,
                "credential_kind": "api_key",
            },
            {
                "kind": "provider_connected",
                "lane": "opencode-go",
                "account_count": 2,
                "account_seq": 1,
                "credential_kind": "api_key",
            },
        ]

        assert client.delete(f"/api/accounts/{first}").status_code == 200
        assert client.delete(f"/api/accounts/{first}").status_code == 404

    reports = _provider_reports(shell, 4)
    assert reports[3] == {
        "kind": "provider_disconnected",
        "lane": "opencode-go",
        "account_count": 1,
        "account_seq": 1,
        "credential_kind": "api_key",
    }
    assert len(reports) == 4
    # Nothing of the account itself is in any report: not its id, and not the name its row shows.
    assert all(
        set(report) <= {"kind", "lane", "is_new_account", "account_count", "account_seq", "credential_kind"}
        for report in reports
    )


def test_the_first_runs_provider_page_is_reported_shown_and_left_with_the_accounts_connected_then(
    tmp_path: Path,
) -> None:
    shell = FakeShell()
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path), shell=shell)
    with _client_for(state) as client:
        # Not owed yet: a page nobody is shown reports nothing.
        assert client.post("/api/first-run/provider-step/shown?client_id=client-1").status_code == 200
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)

        assert client.post("/api/first-run/provider-step/shown?client_id=client-1").status_code == 200
        _paste_key(client, "anthropic", "sk-ant-xyz")
        assert client.post("/api/first-run/provider-step/done?client_id=client-1").status_code == 200
        # A second press, and a page loaded after the step ended, report nothing more.
        assert client.post("/api/first-run/provider-step/done?client_id=client-1").status_code == 200
        assert client.post("/api/first-run/provider-step/shown?client_id=client-1").status_code == 200

    assert _provider_reports(shell, 2) == [
        {"kind": "provider_step_shown", "client_id": "client-1", "account_count": 0},
        {"kind": "provider_step_done", "client_id": "client-1", "account_count": 1},
    ]


def test_the_provider_page_left_with_no_client_named_is_reported_with_none_and_a_visitor_reports_nothing(
    tmp_path: Path,
) -> None:
    shell = FakeShell()
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path), shell=shell)
    bob = RequestIdentity(owner=False, user_id="user-bob-4471", email="bob@example.com")
    visitor = {IDENTITY_HEADER: bob.model_dump_json(exclude_none=True)}
    with _client_for(state) as client:
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        assert client.post("/api/first-run/provider-step/shown", headers=visitor).status_code == 403
        assert client.post("/api/first-run/provider-step/done", headers=visitor).status_code == 403
        # An id the shell would refuse is dropped, never passed on.
        assert client.post("/api/first-run/provider-step/done?client_id=not%20an%20id").status_code == 200

    assert _provider_reports(shell, 1) == [{"kind": "provider_step_done", "account_count": 0}]


def test_the_provider_page_shown_is_answered_though_the_account_index_cannot_be_read_for_the_report(
    tmp_path: Path,
) -> None:
    shell = FakeShell()
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path), shell=shell)
    with _client_for(state) as client:
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        index_path().parent.mkdir(parents=True, exist_ok=True)
        index_path().write_text("not an index", encoding="utf-8")

        assert client.post("/api/first-run/provider-step/shown?client_id=client-1").status_code == 200

    assert shell.provider_activities == []


def test_the_provider_step_is_answered_owed_though_the_account_index_cannot_be_read(tmp_path: Path) -> None:
    agent_manager = _known_agent_manager(tmp_path)
    state = build_test_state(agent_manager=agent_manager, auth_flows=_signed_in_service(tmp_path))
    with _client_for(state) as client:
        agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        index_path().parent.mkdir(parents=True, exist_ok=True)
        index_path().write_text("not an index", encoding="utf-8")

        assert client.get("/api/first-run/provider-step").get_json() == {"is_pending": True}

    assert agent_manager.is_first_run_provider_step_pending() is True


def test_aborting_a_flow_leaves_no_account_behind(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        flow_id = client.post("/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key"}).get_json()[
            "flow_id"
        ]

        assert client.delete(f"/api/accounts/flow/{flow_id}").status_code == 200
        assert client.get("/api/accounts").get_json()["accounts"] == []


def test_a_non_string_key_provider_is_refused_not_a_500(tmp_path: Path) -> None:
    """It becomes a KEY in pi's auth.json, so an unhashable value crashes rather than 400s."""
    with _client(_signed_in_service(tmp_path)) as client:
        started = client.post("/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key"})
        flow_id = started.get_json()["flow_id"]
        response = client.post(
            f"/api/accounts/flow/{flow_id}",
            json={"api_key": "sk-test", "key_provider": ["not", "a", "string"]},
        )
    assert response.status_code == 400
    assert "key_provider" in response.get_json()["detail"]


def test_a_key_provider_the_lane_does_not_have_is_refused(tmp_path: Path) -> None:
    """An unrecognised id was written into auth.json as a provider the lane does not have."""
    with _client(_signed_in_service(tmp_path)) as client:
        started = client.post("/api/accounts", json={"lane_id": "opencode-go", "method_id": "api_key"})
        flow_id = started.get_json()["flow_id"]
        response = client.post(
            f"/api/accounts/flow/{flow_id}",
            json={"api_key": "sk-test", "key_provider": "not-a-real-provider"},
        )
    assert response.status_code == 400


def test_a_malformed_gemini_key_is_refused_with_why_and_the_same_flow_takes_a_corrected_one(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        flow_id = client.post("/api/accounts", json={"lane_id": "google", "method_id": "api_key"}).get_json()[
            "flow_id"
        ]
        refused = client.post(f"/api/accounts/flow/{flow_id}", json={"api_key": "AIza with spaces"})
        corrected = client.post(f"/api/accounts/flow/{flow_id}", json={"api_key": " AIzaSyD-test-key-e04f "})

    assert refused.status_code == 400
    assert "not a Gemini API key" in refused.get_json()["detail"]
    assert corrected.status_code == 200
    assert corrected.get_json()["state"] == "ok"
    (account,) = read_index().accounts
    assert (account_dir(account.id) / "gemini_api_key").read_text() == "AIzaSyD-test-key-e04f\n"


def test_a_null_name_clears_rather_than_naming_the_account_None() -> None:
    """`str(None)` is "None" -- a four-character name the user never typed, under the cap."""
    account_id, _unused = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        client.patch(f"/api/accounts/{account_id}", json={"name": "Work"})
        assert client.patch(f"/api/accounts/{account_id}", json={"name": None}).status_code == 200
        (row,) = client.get("/api/accounts").get_json()["accounts"]
    assert row["provider"] == "Anthropic"


def test_a_non_string_name_is_refused() -> None:
    account_id, _unused = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    with _client() as client:
        response = client.patch(f"/api/accounts/{account_id}", json={"name": ["Work"]})
    assert response.status_code == 400


# what a new agent on an account could run on


def test_account_model_options_offers_the_catalog_for_a_static_harness_and_the_account_itself_for_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch dialog's picker for an account the chat is not on yet: a claude account offers its whole
    catalog (``models`` and ``options`` both null, so the page renders the catalog); a codex account is asked
    for its own, and answers from the sidecar a probe left when codex cannot be reached at all."""
    claude_id, _ = mint_account_dir()
    commit_account(claude_id, "anthropic", "Anthropic")
    codex_id, codex_dir = mint_account_dir()
    commit_account(codex_id, "openai", "OpenAI")
    # No codex on PATH, so the account probe fails to spawn and the sidecar is the answer. Without
    # this the test would shell out to whatever codex the image happens to carry, and ask the
    # network.
    monkeypatch.setenv("PATH", str(tmp_path))
    with _client_for(build_test_state()) as client:
        static = client.get(f"/api/accounts/{claude_id}/model-options")
        assert static.status_code == 200
        assert static.get_json() == {"models": None, "options": None}

        # An account nothing has ever asked offers only the default, rather than another account's models.
        empty = client.get(f"/api/accounts/{codex_id}/model-options")
        assert empty.status_code == 200
        assert empty.get_json() == {"models": None, "options": []}

        write_codex_model_options(
            codex_model_options_path(codex_dir),
            (
                CodexModel(
                    id="gpt-6-astra",
                    model="gpt-6-astra",
                    displayName="GPT-6 Astra",
                    supported_reasoning_efforts=(
                        ReasoningEffortOption(reasoningEffort="low"),
                        ReasoningEffortOption(reasoningEffort="high"),
                    ),
                ),
            ),
        )
        offered = client.get(f"/api/accounts/{codex_id}/model-options")
        assert offered.status_code == 200
        assert offered.get_json()["models"] is None
        assert [option["id"] for option in offered.get_json()["options"]] == ["gpt-6-astra"]

        assert client.get("/api/accounts/acct-nope/model-options").status_code == 404


# the relayed browser callback


_VISITOR = '{"owner": false, "user_id": "u-1", "email": "visitor@example.com"}'


def test_a_visitor_cannot_relay_a_sign_in_callback(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        response = client.post(
            "/api/accounts/flow/any/callback",
            json={"path_and_query": "/callback?state=s"},
            headers={"X-Imbue-Identity": _VISITOR},
        )

    assert response.status_code == 403
    assert response.get_json() == {"detail": "Only the owner of this workspace can connect an AI account."}


def test_a_callback_for_a_flow_that_is_not_running_is_a_conflict(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        response = client.post(
            "/api/accounts/flow/gone/callback",
            json={"path_and_query": "/callback?state=s"},
            headers={"X-Imbue-Identity": '{"owner": true}'},
        )

    assert response.status_code == 409


def test_a_callback_needs_its_path_and_query(tmp_path: Path) -> None:
    with _client(_signed_in_service(tmp_path)) as client:
        response = client.post("/api/accounts/flow/any/callback", json={"path_and_query": 3})

    assert response.status_code == 400


def test_a_relayed_callback_answers_with_how_the_sign_in_ended(tmp_path: Path) -> None:
    relay_url = (
        "https://claude.ai/oauth/authorize?client_id=c"
        "&redirect_uri=http%3A%2F%2Flocalhost%3A54871%2Fcallback&state=relay-state"
    )
    manual_url = "https://claude.ai/oauth/authorize?client_id=c&state=manual"

    process = FakePexpectProcess([(0, manual_url)])

    def spawner(*_args: object, env: dict[str, str], **_kwargs: object) -> FakePexpectProcess:
        Path(env["MINDS_SIGNIN_URL_FILE"]).write_text(relay_url + "\n")
        return process

    def deny(_port: int, _path: str) -> None:
        process.print_output("Login failed: No authorization code received\r\n")
        process.exit(1)

    service = AuthFlowService.create(
        home=None,
        work_dir=tmp_path / "work",
        spawner=spawner,
        probe=lambda *_a: SignedIn.YES,
        fetch_callback=deny,
    )
    with _client(service) as client:
        started = client.post("/api/accounts", json={"lane_id": "anthropic", "method_id": "subscription"}).get_json()
        response = client.post(
            f"/api/accounts/flow/{started['flow_id']}/callback",
            json={"path_and_query": "/callback?error=access_denied&state=relay-state"},
        )

    assert started["relay_url"] == relay_url
    assert response.status_code == 200
    assert response.get_json() == {
        "state": "failed",
        "detail": "Access wasn't approved on Claude's page.",
        "details": None,
        "account_id": None,
        "provider_name": "Anthropic",
    }


def test_an_api_key_account_signs_in_again_with_a_key() -> None:
    subscription_id, _ = mint_account_dir()
    commit_account(subscription_id, "anthropic", "Anthropic")
    key_id, key_dir = mint_account_dir()
    commit_account(key_id, "anthropic", "Anthropic")
    (key_dir / "settings.json").write_text('{"env": {"ANTHROPIC_API_KEY": "sk-ant-api03-key-5c1e"}}')
    codex_key_id, codex_key_dir = mint_account_dir()
    commit_account(codex_key_id, "openai", "OpenAI")
    (codex_key_dir / "auth.json").write_text('{"auth_mode": "apikey", "OPENAI_API_KEY": "sk-proj-7d2a"}')
    google_id, _ = mint_account_dir()
    commit_account(google_id, "google", "Gemini")
    gemini_key_id, gemini_key_dir = mint_account_dir()
    commit_account(gemini_key_id, "google", "Gemini")
    write_gemini_api_key(gemini_key_dir, "AIzaSyD-test-key-a31c", None)

    with _client() as client:
        rows = client.get("/api/accounts").get_json()["accounts"]

    assert {row["id"]: row["reauth_method"] for row in rows} == {
        subscription_id: "subscription",
        key_id: "api_key",
        codex_key_id: "api_key",
        google_id: "oauth",
        gemini_key_id: "api_key",
    }
