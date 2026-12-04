"""Tests for message_chat.py: the chat-app send and create, their retries, and the `mngr` backoffs.

The script is driven through ``main`` with an injected clock and sleeper so the retry windows
elapse without waiting; the chat app is the ``fake_chat_app`` fixture over loopback and
``mngr`` is the recording fake the ``fake_mngr`` fixture puts on PATH.
"""

from __future__ import annotations

import http.client
import io
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from imbue.chat.recurring_chats import RECURRING_CHAT_KEY_PATTERN
from mngr_cli_contract.contract import assert_mngr_argv_valid
from update_self_skill import update_agent_upgrade

from workspace_bare_scripts import message_chat

_CHAT_ID = "agent-0123456789abcdef0123456789abcdef"


class _FakeClock:
    """A clock that advances by ``step`` on every read, so a retry window elapses in a few reads."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class _Tty(io.StringIO):
    """A stdin that reads as a terminal, so no message was piped in."""

    def isatty(self) -> bool:
        return True


def _make_the_chat_app_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the script at a registry whose chat row names a port nothing listens on, so the
    connection fails outright."""
    registry = tmp_path / "unreachable-apps.toml"
    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:9"\n')
    monkeypatch.setenv(message_chat.ENV_APPS_FILE, str(registry))


def _run(
    *args: str,
    stdin: str = "",
    clock_step: float = 0.0,
) -> tuple[int, list[float]]:
    slept: list[float] = []
    stdin_stream = io.StringIO(stdin)
    rc = message_chat.main(
        [_CHAT_ID, *args],
        stdin=stdin_stream,
        clock=_FakeClock(clock_step),
        sleep=slept.append,
    )
    return rc, slept


def _run_create(
    *args: str,
    stdin: str = "",
    clock_step: float = 0.0,
) -> tuple[int, list[float]]:
    slept: list[float] = []
    rc = message_chat.main(
        ["--create", *args],
        stdin=io.StringIO(stdin),
        clock=_FakeClock(clock_step),
        sleep=slept.append,
    )
    return rc, slept


def _mngr_calls(record: Path) -> list[dict[str, Any]]:
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text().splitlines()]


def _calls_after_the_listing(record: Path) -> list[dict[str, Any]]:
    """The ``mngr`` calls a send or restart backoff made after listing the chat's members, which
    it does first to find the agent to address."""
    listing, *rest = _mngr_calls(record)
    assert listing["argv"][0] == "list"
    return rest


# What ``mngr message --format jsonl`` prints for an agent the text reached.
_MESSAGE_SENT_LINE = (
    json.dumps(
        {
            "event": "message_sent",
            "agent": "some-chat",
            "message": "Message sent successfully",
        }
    )
    + "\n"
)


def _listed_member(agent_id: str, seq: int, archived_at: str = "") -> str:
    """One line of the backoff's ``mngr list`` of a chat's members: id, ``chat_seq``, ``archived_at``."""
    return f"{agent_id}|{seq}|{archived_at}\n"


_ARCHIVED_AT = "2026-11-20T10:00:00+00:00"

_CREATED_ANSWER = (
    201,
    {"chat_id": _CHAT_ID, "name": "assist-1a2b3c", "display_name": "assist-1a2b3c"},
)


def test_a_delivered_send_posts_the_text_with_a_minted_id_and_no_client_fields(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    rc, slept = _run("-m", "hello there")

    assert rc == message_chat.EXIT_DELIVERED
    assert slept == []
    [(path, body)] = fake_chat_app.posted
    assert path == f"/api/chats/{_CHAT_ID}/message"
    assert body["message"] == "hello there"
    assert len(body["message_id"]) == 32
    assert set(body) == {"message", "message_id"}
    assert _mngr_calls(fake_mngr) == []


def test_the_message_comes_from_a_file_or_stdin_when_not_given_inline(
    fake_chat_app: Any, fake_mngr: Path, tmp_path: Path
) -> None:
    message_file = tmp_path / "task.md"
    message_file.write_text("from the file\n")

    assert _run("--message-file", str(message_file))[0] == message_chat.EXIT_DELIVERED
    assert _run(stdin="from stdin\n")[0] == message_chat.EXIT_DELIVERED

    assert [body["message"] for _path, body in fake_chat_app.posted] == [
        "from the file\n",
        "from stdin\n",
    ]


def test_a_dash_initial_message_is_taken_when_bound_with_an_equals_sign(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    """``--message=-continue`` is how a caller (``create_worker.py reply``) hands over a reply
    that begins with a dash; as a separate ``-m`` value, argparse would read it as an option."""
    rc, _ = _run("--message=-continue")

    assert rc == message_chat.EXIT_DELIVERED
    [(_path, body)] = fake_chat_app.posted
    assert body["message"] == "-continue"


# ``--system`` is the flag's old name, which a browser app still running the pre-update code
# passes until the update restarts it.
@pytest.mark.parametrize("flag", ["--browser-fleet", "--system"])
def test_a_browser_fleet_nudge_is_wrapped_in_the_sentinel(
    fake_chat_app: Any, fake_mngr: Path, flag: str
) -> None:
    rc, _ = _run(flag, "-m", "the browser is yours again")

    assert rc == message_chat.EXIT_DELIVERED
    [(_path, body)] = fake_chat_app.posted
    assert (
        body["message"]
        == "<agentic-browser-fleet>the browser is yours again</agentic-browser-fleet>"
    )


def test_a_blocked_send_exits_seven_and_is_never_resent(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_chat_app.answers = [
        (
            500,
            {
                "detail": "a permission dialog is holding the input",
                "kind": "input_blocked",
            },
        )
    ]

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED_BUT_BLOCKED
    assert "a permission dialog is holding the input" in capsys.readouterr().err
    assert len(fake_chat_app.posted) == 1
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "status, body",
    [
        (500, {"detail": "the agent's pane is gone", "kind": "agent_unreachable"}),
        (409, {"detail": "the chat is converging"}),
        (400, {"detail": "bad request"}),
    ],
)
def test_a_refusal_fails_without_the_backoff(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    status: int,
    body: dict[str, str],
) -> None:
    fake_chat_app.answers = [(status, body)]

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert body["detail"] in capsys.readouterr().err
    assert _mngr_calls(fake_mngr) == []


def test_a_not_ready_answer_is_retried_until_the_chat_app_takes_the_message(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [
        (503, {"detail": "the agent list is not known yet"}),
        (503, {"detail": "the agent list is not known yet"}),
        (200, {"status": "ok"}),
    ]

    rc, slept = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED
    assert slept == [message_chat.NOT_READY_RETRY_INTERVAL_SECONDS] * 2
    assert len(fake_chat_app.posted) == 3
    # Every retry carries the same message id: it is one message, however many attempts.
    assert len({body["message_id"] for _path, body in fake_chat_app.posted}) == 1
    assert _mngr_calls(fake_mngr) == []


def test_a_not_ready_answer_that_outlasts_the_window_is_a_failure_not_a_backoff(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_chat_app.answers = [(503, {"detail": "still starting"})]

    rc, slept = _run(
        "-m", "hello", clock_step=message_chat.NOT_READY_RETRY_WINDOW_SECONDS / 4
    )

    assert rc == message_chat.EXIT_FAILED
    assert slept
    assert "still starting" in capsys.readouterr().err
    assert _mngr_calls(fake_mngr) == []


def test_an_unreachable_chat_app_hands_the_message_to_mngr_and_keeps_its_blocked_status(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_EXIT", "7")

    rc, slept = _run("--browser-fleet", "-m", "wake up")

    assert rc == message_chat.EXIT_DELIVERED_BUT_BLOCKED
    assert slept == []
    [call] = _calls_after_the_listing(fake_mngr)
    assert call["argv"][:4] == ["message", _CHAT_ID, "--start", "--message-file"]
    assert call["text"] == "<agentic-browser-fleet>wake up</agentic-browser-fleet>"
    # The argv is hand-built, so the live CLI, not the fake, is what says it is well-formed.
    assert_mngr_argv_valid(["mngr", *call["argv"]])


@pytest.mark.parametrize("mode", ["send", "create"])
def test_a_backoff_mngr_that_timed_out_is_a_failure_not_this_scripts_absence(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """mngr exits 2 on a timeout, and 2 out of this script means it never ran or never
    understood the request -- what Imbue Studio reads as "this template has no such script"
    before running its own `mngr`. Pass mngr's 2 through and a timed-out backoff create is
    answered with a second create of the same chat."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_EXIT", "2")

    rc, _ = _run("-m", "x") if mode == "send" else _run_create("-m", "x")

    assert rc == message_chat.EXIT_FAILED
    acting_calls = (
        _calls_after_the_listing(fake_mngr)
        if mode == "send"
        else _mngr_calls(fake_mngr)
    )
    assert len(acting_calls) == 1


def test_a_backoff_with_no_mngr_on_path_is_a_failure_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert "could not run `mngr`" in capsys.readouterr().err


def test_a_connection_dropped_after_the_connect_is_a_failure_not_a_backoff(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once the chat app has taken the connection, a drop is a failure: the request may have
    been acted on, so resending it through ``mngr message`` could deliver the text twice."""
    fake_chat_app.drop_connections = True

    rc, slept = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert slept == []
    assert "dropped the request" in capsys.readouterr().err
    assert len(fake_chat_app.posted) == 1
    assert _mngr_calls(fake_mngr) == []


def test_a_persisting_404_hands_the_message_to_mngr(
    fake_chat_app: Any, fake_mngr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_chat_app.answers = [(404, {"detail": "Agent 'x' not found"})]
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, slept = _run(
        "-m", "hello", clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS / 4
    )

    assert rc == message_chat.EXIT_DELIVERED
    assert slept and all(
        interval == message_chat.UNKNOWN_RETRY_INTERVAL_SECONDS for interval in slept
    )
    [call] = _calls_after_the_listing(fake_mngr)
    # `--start` mirrors the chat app's revive-on-send, so a stopped agent is reached either way.
    assert call["argv"][:3] == ["message", _CHAT_ID, "--start"]
    assert call["text"] == "hello"
    assert_mngr_argv_valid(["mngr", *call["argv"]])


def test_a_chat_neither_the_chat_app_nor_mngr_knows_is_gone(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """mngr exits 0 for an id that matches no agent, having sent nothing; only its missing
    ``message_sent`` event says so."""
    fake_chat_app.answers = [(404, {"detail": "Chat 'x' not found"})]

    rc, _ = _run("-m", "hello", clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS)

    assert rc == message_chat.EXIT_CHAT_GONE
    assert f"found no agent with id {_CHAT_ID}" in capsys.readouterr().err
    assert len(_calls_after_the_listing(fake_mngr)) == 1


def test_a_failed_mngr_send_passes_its_reason_on(
    fake_chat_app: Any,
    fake_mngr: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With ``--format jsonl`` mngr gives a send's failure reason only as an event on stdout."""
    fake_chat_app.answers = [(404, {"detail": "Chat 'x' not found"})]
    monkeypatch.setenv(
        "FAKE_MNGR_STDOUT",
        json.dumps(
            {
                "event": "message_error",
                "agent": "some-chat",
                "error": "the agent's host is unreachable",
            }
        )
        + "\n",
    )
    monkeypatch.setenv("FAKE_MNGR_EXIT", "1")

    rc, _ = _run("-m", "hello", clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS)

    assert rc == message_chat.EXIT_FAILED
    assert "some-chat: the agent's host is unreachable" in capsys.readouterr().err


def test_an_unreachable_chat_app_and_no_agent_by_the_id_is_a_failure_not_a_gone_chat(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr's labels only mirror the chat's record, which the chat app holds; with the chat
    app down, nothing here can say the chat itself is gone."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert len(_calls_after_the_listing(fake_mngr)) == 1


def test_a_send_reads_the_registry_and_runs_mngr_in_the_repo_root_it_is_given(
    fake_chat_app: Any, fake_mngr: Path, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    registry = root / message_chat.DEFAULT_APPS_FILE
    registry.parent.mkdir(parents=True)
    registry.write_text(
        f'[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:{fake_chat_app.server_address[1]}"\n'
    )

    rc = message_chat.send(
        _CHAT_ID, "hello", environ={}, clock=_FakeClock(0.0), sleep=[].append, cwd=root
    )

    assert rc == message_chat.EXIT_DELIVERED
    assert len(fake_chat_app.posted) == 1
    assert _mngr_calls(fake_mngr) == []

    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:9"\n')
    message_chat.send(
        _CHAT_ID, "hello", environ={}, clock=_FakeClock(0.0), sleep=[].append, cwd=root
    )

    for call in _mngr_calls(fake_mngr):
        assert Path(call["cwd"]) == root.resolve()
    assert len(_calls_after_the_listing(fake_mngr)) == 1


def test_a_404_that_clears_within_the_window_is_delivered_by_the_chat_app(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [(404, {"detail": "not yet"}), (200, {"status": "ok"})]

    rc, slept = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED
    assert slept == [message_chat.UNKNOWN_RETRY_INTERVAL_SECONDS]
    assert len(fake_chat_app.posted) == 2
    assert _mngr_calls(fake_mngr) == []


def test_the_chat_app_url_comes_from_the_registry_row_else_the_fixed_port(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = tmp_path / "apps.toml"

    assert message_chat.chat_app_url({}, tmp_path) == message_chat.CHAT_APP_FALLBACK_URL

    registry.write_text('[[apps]]\nname = "terminal"\nurl = "http://127.0.0.1:7681"\n')
    assert (
        message_chat.chat_app_url({message_chat.ENV_APPS_FILE: str(registry)}, tmp_path)
        == message_chat.CHAT_APP_FALLBACK_URL
    )

    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:8123/"\n')
    assert (
        message_chat.chat_app_url({message_chat.ENV_APPS_FILE: str(registry)}, tmp_path)
        == "http://127.0.0.1:8123"
    )
    # A missing or rowless registry is the expected "not registered yet"; nothing is said.
    assert capsys.readouterr().err == ""

    registry.write_text("not toml at all [[")
    assert (
        message_chat.chat_app_url({message_chat.ENV_APPS_FILE: str(registry)}, tmp_path)
        == message_chat.CHAT_APP_FALLBACK_URL
    )
    # One that exists but does not parse is a real fault, so it is named before the fallback.
    assert f"{registry} does not parse" in capsys.readouterr().err


def test_no_message_on_a_terminal_is_a_usage_error(
    fake_chat_app: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        message_chat.main([_CHAT_ID], stdin=_Tty())

    # argparse's usage code, distinct from EXIT_FAILED ("the send failed").
    assert raised.value.code == 2
    assert "no message given" in capsys.readouterr().err
    assert fake_chat_app.posted == []


def test_a_create_asks_the_chat_app_to_wait_and_prints_the_chat_it_made(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_chat_app.answers = [_CREATED_ANSWER]

    rc, slept = _run_create(
        "--name",
        "assist-1a2b3c",
        "--label",
        "auto_open=true",
        "--label",
        "assist=true",
        "-m",
        "/assist it broke",
    )

    assert rc == message_chat.EXIT_DELIVERED
    assert slept == []
    [(path, body)] = fake_chat_app.posted
    assert path == message_chat.CREATE_CHAT_PATH
    assert body == {
        "name": "assist-1a2b3c",
        "message": "/assist it broke",
        "labels": {"auto_open": "true", "assist": "true"},
        "should_wait": True,
    }
    # The one stdout line is the chat's identity, for a caller that stamps it somewhere.
    assert json.loads(capsys.readouterr().out) == _CREATED_ANSWER[1]
    assert _mngr_calls(fake_mngr) == []


def test_a_create_with_no_message_on_a_terminal_sends_an_empty_first_message(
    fake_chat_app: Any,
) -> None:
    fake_chat_app.answers = [_CREATED_ANSWER]

    rc = message_chat.main(
        ["--create"], stdin=_Tty(), clock=_FakeClock(0.0), sleep=lambda _: None
    )

    assert rc == message_chat.EXIT_DELIVERED
    [(_, body)] = fake_chat_app.posted
    assert body["message"] == "" and body["name"] == "" and body["labels"] == {}


@pytest.mark.parametrize(
    "status, body",
    [
        (
            500,
            {
                "detail": "mngr create exited with code 1\nError: no provider account is signed in"
            },
        ),
        (
            409,
            {
                "detail": "A chat named 'assist-1a2b3c' already exists; pick another name"
            },
        ),
        (
            400,
            {
                "detail": "The chat app sets display_name itself; a create cannot restate them"
            },
        ),
        (504, {"detail": "Chat 'assist-1a2b3c' is still being created"}),
    ],
)
def test_a_create_the_chat_app_refused_or_failed_is_final_without_the_backoff(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    status: int,
    body: dict[str, str],
) -> None:
    fake_chat_app.answers = [(status, body)]

    rc, _ = _run_create("--name", "assist-1a2b3c", "-m", "/assist it broke")

    assert rc == message_chat.EXIT_FAILED
    captured = capsys.readouterr()
    assert body["detail"] in captured.err
    assert captured.out == ""
    assert _mngr_calls(fake_mngr) == []


def test_a_not_ready_create_is_retried_until_the_chat_app_takes_it(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [
        (503, {"detail": "Agent list not known yet"}),
        (503, {"detail": "Agent list not known yet"}),
        _CREATED_ANSWER,
    ]

    rc, slept = _run_create("-m", "/assist", clock_step=1.0)

    assert rc == message_chat.EXIT_DELIVERED
    assert slept == [message_chat.NOT_READY_RETRY_INTERVAL_SECONDS] * 2
    assert len(fake_chat_app.posted) == 3
    assert _mngr_calls(fake_mngr) == []


def test_an_unreachable_chat_app_hands_the_create_to_mngr_with_the_same_terms(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_STDOUT",
        '{"event": "created", "agent_id": "%s", "host_id": "h", "host_name": "ws"}\n'
        % _CHAT_ID,
    )

    rc, _ = _run_create(
        "--name",
        "update-self-1a2b3c",
        "--label",
        "auto_open=true",
        "-m",
        "/update-self",
    )

    assert rc == message_chat.EXIT_DELIVERED
    [call] = _mngr_calls(fake_mngr)
    assert call["argv"][:2] == ["create", "update-self-1a2b3c"]
    assert call["argv"][call["argv"].index("--template") + 1] == "chat"
    assert "--no-connect" in call["argv"]
    labels = [
        call["argv"][i + 1]
        for i, token in enumerate(call["argv"])
        if token == "--label"
    ]
    assert labels == ["user_created=true", "auto_open=true"]
    assert "-S" not in call["argv"]
    assert call["text"] == "/update-self"
    assert call["argv"][-2:] == ["--format", "jsonl"]
    assert_mngr_argv_valid(["mngr", *call["argv"]])
    # The backoff keeps the stdout contract: the chat's id, read from mngr's created event.
    assert json.loads(capsys.readouterr().out) == {
        "chat_id": _CHAT_ID,
        "name": "update-self-1a2b3c",
        "display_name": "update-self-1a2b3c",
    }


def test_a_chat_app_from_before_the_create_fields_hands_the_create_to_mngr(
    fake_chat_app: Any, fake_mngr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route existed before its `should_wait` and `labels` fields, and refuses unknown
    fields by name: the chat app running through an update is one from before them, so its 400 is
    the backoff's case rather than a final refusal."""
    fake_chat_app.answers = [
        (
            400,
            {
                "detail": "2 validation errors for CreateChatRequest\nlabels\n  Extra inputs are not permitted\n"
                "should_wait\n  Extra inputs are not permitted\n"
            },
        )
    ]
    monkeypatch.setenv(
        "FAKE_MNGR_STDOUT",
        '{"event": "created", "agent_id": "%s", "host_id": "h", "host_name": "ws"}\n'
        % _CHAT_ID,
    )

    rc, _ = _run_create("--name", "assist-1a2b3c", "-m", "/assist")

    assert rc == message_chat.EXIT_DELIVERED
    [call] = _mngr_calls(fake_mngr)
    assert call["argv"][:2] == ["create", "assist-1a2b3c"]


def test_a_backoff_create_that_named_no_chat_says_so(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON line is the caller's only handle on the chat, so an id mngr never named has
    to be said out loud rather than shipped as an empty string."""
    fake_chat_app.answers = [(404, {"detail": "not found"})]

    rc, _ = _run_create(
        "-m", "/assist", clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS / 4
    )

    assert rc == message_chat.EXIT_DELIVERED
    captured = capsys.readouterr()
    assert json.loads(captured.out)["chat_id"] == ""
    assert "named no chat" in captured.err


def test_a_chat_app_without_the_create_route_hands_the_create_to_mngr(
    fake_chat_app: Any, fake_mngr: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_chat_app.answers = [(404, {"detail": "not found"})]
    monkeypatch.setenv("FAKE_MNGR_EXIT", "3")

    rc, slept = _run_create(
        "-m", "/assist", clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS / 4
    )

    assert rc == message_chat.EXIT_FAILED
    assert slept and all(
        interval == message_chat.UNKNOWN_RETRY_INTERVAL_SECONDS for interval in slept
    )
    [call] = _mngr_calls(fake_mngr)
    # No name: mngr mints one, as the chat app would have.
    assert call["argv"][:3] == ["create", "--template", "chat"]
    assert_mngr_argv_valid(["mngr", *call["argv"]])


@pytest.mark.parametrize(
    "argv, complaint",
    [
        (["--create", _CHAT_ID, "-m", "x"], "takes no chat id"),
        (["--create", "--browser-fleet", "-m", "x"], "do not apply to --create"),
        (["--create", "--interrupt", "-m", "x"], "do not apply to --create"),
        ([_CHAT_ID, "--name", "n", "-m", "x"], "apply only with --create"),
        ([_CHAT_ID, "--label", "a=b", "-m", "x"], "apply only with --create"),
        (["--create", "--label", "novalue", "-m", "x"], "takes NAME=VALUE"),
        (["-m", "x"], "a chat id is required"),
        ([_CHAT_ID, "--template", "chat", "-m", "x"], "only with --recurrence-key"),
        ([_CHAT_ID, "--account", "a", "-m", "x"], "only with --recurrence-key"),
        ([_CHAT_ID, "--adopt-chat", "c", "-m", "x"], "only with --recurrence-key"),
        ([_CHAT_ID, "--request-id", "r", "-m", "x"], "only with --recurrence-key"),
        (["--create", "--template", "chat", "-m", "x"], "only with --recurrence-key"),
        (["--create", "--account", "a", "-m", "x"], "only with --recurrence-key"),
        (["--create", "--adopt-chat", "c", "-m", "x"], "only with --recurrence-key"),
        (["--create", "--request-id", "r", "-m", "x"], "only with --recurrence-key"),
    ],
)
def test_the_two_modes_refuse_each_others_arguments(
    fake_chat_app: Any,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    complaint: str,
) -> None:
    with pytest.raises(SystemExit) as raised:
        message_chat.main(
            argv, stdin=io.StringIO(""), clock=_FakeClock(0.0), sleep=lambda _: None
        )

    assert raised.value.code == 2
    assert complaint in capsys.readouterr().err
    assert fake_chat_app.posted == []


# What ``mngr start --format jsonl`` ends with when it matched and restarted the agent.
_START_RESULT_LINE = (
    json.dumps(
        {
            "event": "start_result",
            "started_agents": ["some-chat"],
            "count": 1,
            "was_host_started": False,
        }
    )
    + "\n"
)


def _write_updates_config(repo_root: Path, content: str) -> None:
    path = repo_root / message_chat.UPDATES_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def test_an_interrupt_restarts_the_chat_then_sends_the_message(
    fake_chat_app: Any,
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_DELIVERED
    [(interrupt_path, interrupt_body), (message_path, message_body)] = (
        fake_chat_app.posted
    )
    assert interrupt_path == f"/api/chats/{_CHAT_ID}/interrupt"
    # Anything queued for the agent is resent after the restart rather than dropped, and the
    # agent comes back on the files the workspace's mngr writes.
    assert interrupt_body == {"keep_queue": True, "upgrade_agent_files": True}
    assert message_path == f"/api/chats/{_CHAT_ID}/message"
    assert message_body["message"] == "you are back"
    assert _mngr_calls(fake_mngr) == []
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("updates_config", "expected_body"),
    [
        ("upgrade_agents = true\n", {"keep_queue": True, "upgrade_agent_files": True}),
        ("# nothing set\n", {"keep_queue": True, "upgrade_agent_files": True}),
        ("upgrade_agents = false\n", {"keep_queue": True}),
        ('upgrade_agents = "no"\n', {"keep_queue": True, "upgrade_agent_files": True}),
        ("upgrade_agents =\n", {"keep_queue": True, "upgrade_agent_files": True}),
    ],
    ids=["on", "unset", "off", "not-a-bool", "not-toml"],
)
def test_an_interrupt_asks_to_upgrade_the_agent_files_unless_the_template_turns_it_off(
    fake_chat_app: Any,
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    updates_config: str,
    expected_body: dict[str, bool],
) -> None:
    _write_updates_config(tmp_path, updates_config)
    monkeypatch.chdir(tmp_path)

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_DELIVERED
    assert fake_chat_app.posted[0][1] == expected_body


def test_the_switch_is_the_one_update_self_reads_for_its_own_restarts() -> None:
    assert (
        message_chat.UPDATES_CONFIG_PATH
        == update_agent_upgrade.UPDATES_CONFIG_PATH.as_posix()
    )
    assert message_chat.UPGRADE_AGENTS_KEY == update_agent_upgrade.UPGRADE_AGENTS_KEY


@pytest.mark.parametrize(
    ("answer", "expected_err"),
    [
        (
            {
                "status": "ok",
                "agent_files": "failed",
                "agent_files_detail": "swap: disk full",
            },
            f"Chat {_CHAT_ID} restarted, but its agent files could not be updated: swap: disk full\n",
        ),
        (
            {
                "status": "ok",
                "agent_files": "unsupported",
                "agent_files_detail": "agent type 'pi' has no upgrade support",
            },
            f"Chat {_CHAT_ID} restarted, but its agent files cannot be updated for its kind of agent: "
            "agent type 'pi' has no upgrade support\n",
        ),
        ({"status": "ok", "agent_files": "upgraded", "agent_files_detail": ""}, ""),
        ({"status": "ok", "agent_files": "current", "agent_files_detail": ""}, ""),
    ],
    ids=["failed", "unsupported", "upgraded", "current"],
)
def test_a_restart_that_left_the_agent_files_as_they_were_says_why_and_still_succeeds(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    answer: dict[str, str],
    expected_err: str,
) -> None:
    fake_chat_app.answers = [(200, answer), (200, {"status": "ok"})]

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_DELIVERED
    assert capsys.readouterr().err == expected_err
    assert [path for path, _body in fake_chat_app.posted] == [
        f"/api/chats/{_CHAT_ID}/interrupt",
        f"/api/chats/{_CHAT_ID}/message",
    ]


def test_an_interrupt_with_no_message_only_restarts_the_chat(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    rc = message_chat.main(
        [_CHAT_ID, "--interrupt"],
        stdin=_Tty(),
        clock=_FakeClock(0.0),
        sleep=lambda _: None,
    )

    assert rc == message_chat.EXIT_DELIVERED
    assert [path for path, _body in fake_chat_app.posted] == [
        f"/api/chats/{_CHAT_ID}/interrupt"
    ]


@pytest.mark.parametrize(
    "answer, expected_complaint",
    [
        # The chat mid-handoff: restarting its agent behind the chat app's back is the thing the
        # refusal exists to prevent.
        ((409, {"detail": "the chat is converging"}), "the chat is converging"),
        # The restart happened, but the queue it was to resend did not land.
        (
            (
                500,
                {
                    "detail": "the agent could not be reached",
                    "kind": "agent_unreachable",
                },
            ),
            "the chat was restarted, but resending what was queued for it failed: "
            "the agent could not be reached",
        ),
    ],
    ids=["refused", "queue-resend-failed"],
)
def test_an_interrupt_the_chat_app_did_not_finish_sends_nothing_and_takes_no_backoff(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, dict[str, str]],
    expected_complaint: str,
) -> None:
    fake_chat_app.answers = [answer]

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_FAILED
    assert expected_complaint in capsys.readouterr().err
    assert len(fake_chat_app.posted) == 1
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "message_args, expected_rc, expected_paths",
    [
        ([], message_chat.EXIT_DELIVERED_BUT_BLOCKED, ["interrupt"]),
        (["-m", "you are back"], message_chat.EXIT_DELIVERED, ["interrupt", "message"]),
    ],
    ids=["no-message", "message"],
)
def test_an_interrupt_whose_queue_landed_behind_a_dialog_is_a_blocked_send_not_a_failure(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    message_args: list[str],
    expected_rc: int,
    expected_paths: list[str],
) -> None:
    """``input_blocked`` is a send that landed and then met a dialog, as a plain send reads it:
    the queue is in the pane, so the message still follows it."""
    fake_chat_app.answers = [
        (500, {"detail": "a dialog is open", "kind": "input_blocked"}),
        (200, {"status": "ok"}),
    ]

    rc = message_chat.main(
        [_CHAT_ID, "--interrupt", *message_args],
        stdin=_Tty(),
        clock=_FakeClock(0.0),
        sleep=lambda _: None,
    )

    assert rc == expected_rc
    assert "its input is blocked: a dialog is open" in capsys.readouterr().err
    assert [path for path, _body in fake_chat_app.posted] == [
        f"/api/chats/{_CHAT_ID}/{route}" for route in expected_paths
    ]
    assert _mngr_calls(fake_mngr) == []


def test_an_unreachable_chat_app_hands_the_restart_and_the_message_to_mngr(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _START_RESULT_LINE + _MESSAGE_SENT_LINE)

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_DELIVERED
    start_call, message_call = _calls_after_the_listing(fake_mngr)
    assert start_call["argv"][:4] == ["start", _CHAT_ID, "--restart", "--no-resume"]
    assert message_call["argv"][:3] == ["message", _CHAT_ID, "--start"]
    assert message_call["text"] == "you are back"
    for call in (start_call, message_call):
        assert_mngr_argv_valid(["mngr", *call["argv"]])


@pytest.mark.parametrize(
    "chat_app_reachable, expected_rc",
    [(True, message_chat.EXIT_CHAT_GONE), (False, message_chat.EXIT_FAILED)],
)
@pytest.mark.parametrize(
    "mngr_stdout, expected_commands",
    [("", ["start"]), (_START_RESULT_LINE, ["start", "message"])],
    ids=["restart-matched-none", "message-matched-none"],
)
def test_a_backoff_that_matched_no_agent_is_a_gone_chat_only_if_the_chat_app_said_so(
    fake_chat_app: Any,
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chat_app_reachable: bool,
    expected_rc: int,
    mngr_stdout: str,
    expected_commands: list[str],
) -> None:
    """mngr exits 0 for a restart or a message that matched nothing; that is a gone chat only
    when the chat app, too, said it does not know it."""
    fake_chat_app.answers = [(404, {"detail": "Chat 'x' not found"})]
    if not chat_app_reachable:
        _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_STDOUT", mngr_stdout)

    rc, _ = _run(
        "--interrupt",
        "-m",
        "you are back",
        clock_step=message_chat.UNKNOWN_RETRY_WINDOW_SECONDS,
    )

    assert rc == expected_rc
    assert [
        call["argv"][0] for call in _calls_after_the_listing(fake_mngr)
    ] == expected_commands


def test_a_chat_no_agent_is_labelled_a_member_of_is_messaged_by_its_own_id(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat that never handed off has no agent carrying its ``chat_id`` label, and its first
    agent, whose id is the chat's id, is the one taking its messages."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED
    listing, message_call = _mngr_calls(fake_mngr)
    assert listing["argv"][0] == "list"
    assert f'labels.chat_id == "{_CHAT_ID}"' in listing["argv"]
    assert_mngr_argv_valid(["mngr", *listing["argv"]])
    assert message_call["argv"][:3] == ["message", _CHAT_ID, "--start"]


_SUCCESSOR_ID = "agent-11111111111111111111111111111111"


def test_a_handed_off_chat_is_messaged_through_its_active_agent_never_its_archived_first(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's id names its first agent, which a handoff stopped and archived; `--start` on
    it would relaunch that agent into its old conversation and deliver the text there."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member(_CHAT_ID, 1, _ARCHIVED_AT) + _listed_member(_SUCCESSOR_ID, 2),
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED
    [message_call] = _calls_after_the_listing(fake_mngr)
    assert message_call["argv"][:3] == ["message", _SUCCESSOR_ID, "--start"]
    assert _CHAT_ID not in message_call["argv"]


def test_the_active_agent_is_the_unarchived_member_with_the_highest_chat_seq(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr lists in its own order, and a successor is labelled before its predecessor is
    archived, so the listing's first unarchived member need not be the active one. The
    positions are compared as numbers: as text, 9 would outrank 10."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member("agent-9", 9)
        + _listed_member("agent-11", 11, _ARCHIVED_AT)
        + _listed_member(_CHAT_ID, 1, _ARCHIVED_AT)
        + _listed_member("agent-10", 10),
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_DELIVERED
    [message_call] = _calls_after_the_listing(fake_mngr)
    assert message_call["argv"][:3] == ["message", "agent-10", "--start"]


def test_a_members_listing_that_failed_sends_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without the listing nothing says whether the chat's first agent is still its active
    one, and `--start` on an archived one relaunches it into its old conversation."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_LIST_EXIT", "1")
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert "`mngr list` exited with code 1" in capsys.readouterr().err


def test_a_members_listing_with_no_mngr_to_run_tries_no_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    err = capsys.readouterr().err
    # The one try is the listing's: the send it would have chosen an agent for never runs.
    assert err.count("could not run `mngr`") == 1
    assert "there is no `mngr` to list the chat's agents" in err


def test_a_chat_whose_every_listed_member_is_archived_sends_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The chat's id names its first agent, which the listing shows archived; with no other
    member to take its place, `--start` on that id would relaunch the archived one."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member(_SUCCESSOR_ID, 2, _ARCHIVED_AT)
        + _listed_member(_CHAT_ID, 1, _ARCHIVED_AT),
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert "every agent `mngr list` shows for the chat is archived" in (
        capsys.readouterr().err
    )


def test_two_unarchived_members_at_the_highest_chat_seq_send_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The chat app gives each member its own position, so two at the top leave the listing
    naming no one agent as the active one."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member(_CHAT_ID, 1, _ARCHIVED_AT)
        + _listed_member(_SUCCESSOR_ID, 2)
        + _listed_member("agent-2b", 2),
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert f"agents {_SUCCESSOR_ID}, agent-2b share chat_seq 2" in (
        capsys.readouterr().err
    )


def test_an_interrupt_backoff_restarts_and_messages_a_handed_off_chats_active_agent(
    fake_mngr: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`mngr start --restart` on the chat's id would relaunch its archived first agent, and the
    message after it would land there; one listing names the agent for both."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member(_CHAT_ID, 1, _ARCHIVED_AT) + _listed_member(_SUCCESSOR_ID, 2),
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _START_RESULT_LINE + _MESSAGE_SENT_LINE)

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_DELIVERED
    start_call, message_call = _calls_after_the_listing(fake_mngr)
    assert start_call["argv"][:4] == [
        "start",
        _SUCCESSOR_ID,
        "--restart",
        "--no-resume",
    ]
    assert message_call["argv"][:3] == ["message", _SUCCESSOR_ID, "--start"]
    assert message_call["text"] == "you are back"


def test_an_interrupt_backoff_whose_members_listing_failed_restarts_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_MNGR_LIST_EXIT", "1")
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _START_RESULT_LINE + _MESSAGE_SENT_LINE)

    rc, _ = _run("--interrupt", "-m", "you are back")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert "`mngr list` exited with code 1" in capsys.readouterr().err


@pytest.mark.parametrize(
    "unreadable_line",
    [f"{_SUCCESSOR_ID}|2", f"{_SUCCESSOR_ID}|2||extra", "|2|", "Warning: slow host"],
    ids=["two-fields", "four-fields", "no-id", "not-a-member"],
)
def test_a_members_listing_with_a_line_that_cannot_be_read_sends_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    unreadable_line: str,
) -> None:
    """A line it cannot read may be the active agent's, so no other member can be taken for it."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        _listed_member(_CHAT_ID, 1, _ARCHIVED_AT) + unreadable_line + "\n",
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert repr(unreadable_line) in capsys.readouterr().err


@pytest.mark.parametrize("unreadable_seq", ["", "two", "-1"])
def test_an_unarchived_member_with_no_readable_chat_seq_sends_nothing(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    unreadable_seq: str,
) -> None:
    """With no position it cannot be ranked against the chat's other unarchived members, so
    any of them could be the active one; an archived member's position is never read."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "FAKE_MNGR_LIST_STDOUT",
        f"{_CHAT_ID}|not-read|{_ARCHIVED_AT}\n"
        + _listed_member(_SUCCESSOR_ID, 2)
        + f"agent-3|{unreadable_seq}|\n",
    )
    monkeypatch.setenv("FAKE_MNGR_STDOUT", _MESSAGE_SENT_LINE)

    rc, _ = _run("-m", "hello")

    assert rc == message_chat.EXIT_FAILED
    assert _calls_after_the_listing(fake_mngr) == []
    assert f"agent agent-3 has no readable chat_seq ({unreadable_seq!r})" in (
        capsys.readouterr().err
    )


def _run_recurrence(
    *args: str,
    stdin: str = "",
    clock_step: float = 0.0,
    post: Callable[
        [str, str, Mapping[str, object]], message_chat.ChatAppAnswer
    ] = message_chat.post_json,
) -> tuple[int, list[float]]:
    slept: list[float] = []
    rc = message_chat.main(
        list(args),
        stdin=io.StringIO(stdin),
        clock=_FakeClock(clock_step),
        sleep=slept.append,
        post=post,
    )
    return rc, slept


class _ScriptedPost:
    """Stands in for ``post_json``, one step per attempt: an exception the attempt raises, or its answer."""

    def __init__(self, steps: list[message_chat.ChatAppAnswer | Exception]) -> None:
        self.steps = list(steps)
        self.bodies: list[Mapping[str, object]] = []

    def __call__(
        self, base_url: str, path: str, body: Mapping[str, object]
    ) -> message_chat.ChatAppAnswer:
        self.bodies.append(body)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


_RECURRENCES_PATH = "/api/recurring-chats/update/recurrences"

_STARTED_BODY = {
    "outcome": "started",
    "chat_id": "agent-1f0a",
    "agent_id": "agent-9c2e",
    "recurrence": 42,
    "is_chat_created": False,
    "is_busy_replaced": True,
    "opening_event_id": "agent-1f0a:switch:41",
    "name": "updates",
    "display_name": "Updates",
}


def test_a_recurrence_posts_the_whole_call_once_and_prints_the_started_answer_as_one_line(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_chat_app.answers = [(200, _STARTED_BODY)]

    rc, slept = _run_recurrence(
        "--recurrence-key",
        "update",
        "--name",
        "Updates",
        "--label",
        "update_dispatch_attempt=a1",
        "--request-id",
        "a1",
        "-m",
        "/update-self",
    )

    assert rc == 0
    assert slept == []
    [(path, body)] = fake_chat_app.posted
    assert path == _RECURRENCES_PATH
    assert body == {
        "recipe": {
            "title": "Updates",
            "template": "chat",
            "labels": {"update_dispatch_attempt": "a1"},
        },
        "opening_message": "/update-self",
        "request_id": "a1",
        "interrupt": False,
        "account": None,
        "adopt_chat_id": None,
    }
    assert capsys.readouterr().out == json.dumps(_STARTED_BODY) + "\n"
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrences_template_interrupt_account_and_chat_to_take_up_reach_their_fields(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [(200, _STARTED_BODY)]

    rc, _ = _run_recurrence(
        "--recurrence-key",
        "update",
        "--template",
        "automation",
        "--interrupt",
        "--account",
        "account-7e1d",
        "--adopt-chat",
        "agent-3b9f",
        "-m",
        "/update-self",
    )

    assert rc == 0
    [(_path, body)] = fake_chat_app.posted
    assert body["recipe"]["template"] == "automation"
    assert body["interrupt"] is True
    assert body["account"] == "account-7e1d"
    assert body["adopt_chat_id"] == "agent-3b9f"
    # The interrupt is the call's own, never the interrupt route's.
    assert [path for path, _body in fake_chat_app.posted] == [_RECURRENCES_PATH]
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_with_no_request_id_carries_one_minted_for_it(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [(200, _STARTED_BODY)]

    rc, _ = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 0
    [(_path, body)] = fake_chat_app.posted
    assert re.fullmatch("[0-9a-f]{32}", body["request_id"])
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrences_opening_message_from_a_file_or_stdin_is_sent_as_written(
    fake_chat_app: Any, fake_mngr: Path, tmp_path: Path
) -> None:
    fake_chat_app.answers = [(200, _STARTED_BODY)]
    message_file = tmp_path / "opening.md"
    message_file.write_text("/update-self from the file\n")

    from_file, _ = _run_recurrence(
        "--recurrence-key", "update", "--message-file", str(message_file)
    )
    from_stdin, _ = _run_recurrence(
        "--recurrence-key", "update", stdin="/update-self from stdin\n"
    )

    assert (from_file, from_stdin) == (0, 0)
    assert [body["opening_message"] for _path, body in fake_chat_app.posted] == [
        "/update-self from the file\n",
        "/update-self from stdin\n",
    ]
    assert _mngr_calls(fake_mngr) == []


def test_a_refused_recurrence_exits_nine_and_prints_the_refusal(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    refusal = {"outcome": "refused", "reason": "busy", "detail": "The chat is working."}
    fake_chat_app.answers = [(409, refusal)]

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 9
    assert slept == []
    assert len(fake_chat_app.posted) == 1
    assert capsys.readouterr().out == json.dumps(refusal) + "\n"
    assert _mngr_calls(fake_mngr) == []


def test_a_failed_recurrence_exits_one_and_prints_the_failure(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    failure = {"outcome": "failed", "detail": "The next agent could not be created."}
    fake_chat_app.answers = [(502, failure)]

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 1
    assert slept == []
    assert len(fake_chat_app.posted) == 1
    assert capsys.readouterr().out == json.dumps(failure) + "\n"
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_the_chat_app_cannot_read_exits_one_and_prints_why(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    invalid = {"outcome": "invalid", "detail": "Unknown template: worker"}
    fake_chat_app.answers = [(400, invalid)]

    rc, slept = _run_recurrence(
        "--recurrence-key", "update", "--template", "worker", "-m", "/update-self"
    )

    assert rc == 1
    assert slept == []
    assert len(fake_chat_app.posted) == 1
    assert capsys.readouterr().out == json.dumps(invalid) + "\n"
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_with_no_chat_app_to_reach_exits_two_with_nothing_on_stdout(
    fake_mngr: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Nothing was sent, so nothing started: 2 means the chat app cannot take the call, and the
    caller gives the update a chat of its own."""
    _make_the_chat_app_unreachable(tmp_path, monkeypatch)

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 2
    assert slept == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "could not connect" in captured.err
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_answered_404_exits_two_at_once(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A chat app from before the operation has no such route; unlike a send's 404, which can
    be a chat not listed yet, this one does not clear by asking again."""
    fake_chat_app.answers = [(404, {"detail": "Not Found"})]

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 2
    assert slept == []
    assert len(fake_chat_app.posted) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Not Found" in captured.err
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "request_id_args", [["--request-id", "a1"], []], ids=["given", "minted"]
)
def test_a_recurrence_whose_request_was_dropped_is_repeated_with_the_same_request_id(
    fake_chat_app: Any, fake_mngr: Path, request_id_args: list[str]
) -> None:
    """The dropped attempt may have started the recurrence; the same request id is what makes
    the repeat get that start's answer rather than a second one (spec section 4.4)."""
    fake_chat_app.requests_left_to_drop = 1
    fake_chat_app.answers = [(200, _STARTED_BODY)]

    rc, _ = _run_recurrence(
        "--recurrence-key", "update", *request_id_args, "-m", "/update-self"
    )

    assert rc == 0
    [(_, first_body), (_, second_body)] = fake_chat_app.posted
    assert first_body == second_body
    if request_id_args:
        assert first_body["request_id"] == "a1"
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_answered_not_ready_asks_again_with_the_same_request_id(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    fake_chat_app.answers = [
        (503, {"detail": "Agent list not known yet"}),
        (200, _STARTED_BODY),
    ]

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 0
    assert slept == [message_chat.NOT_READY_RETRY_INTERVAL_SECONDS]
    [(_, first_body), (_, second_body)] = fake_chat_app.posted
    assert first_body == second_body
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_answered_not_ready_past_its_window_exits_one_with_nothing_on_stdout(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The chat app is up but never got ready, so the call may not be read as one the chat app
    cannot take (2), and there is no answer to print."""
    fake_chat_app.answers = [(503, {"detail": "Agent list not known yet"})]

    rc, slept = _run_recurrence(
        "--recurrence-key",
        "update",
        "-m",
        "/update-self",
        clock_step=message_chat.NOT_READY_RETRY_WINDOW_SECONDS / 4,
    )

    assert rc == 1
    assert slept and all(
        interval == message_chat.NOT_READY_RETRY_INTERVAL_SECONDS for interval in slept
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Agent list not known yet" in captured.err
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "final_answer, expected_rc",
    [
        ((200, _STARTED_BODY), 0),
        (
            (
                502,
                {"outcome": "failed", "detail": "The next agent could not be created."},
            ),
            1,
        ),
    ],
    ids=["started", "failed"],
)
def test_after_a_dropped_recurrence_request_a_failed_connect_and_a_not_ready_answer_are_repeated(
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    final_answer: tuple[int, dict[str, object]],
    expected_rc: int,
) -> None:
    """The dropped attempt may have started the recurrence, and 2 would have the caller give the
    update a chat of its own beside it; so from then on only an answer ends the call, however long
    the chat app takes to come back."""
    post = _ScriptedPost(
        [
            http.client.RemoteDisconnected(
                "Remote end closed connection without response"
            ),
            message_chat.ChatAppUnreachableError("could not connect to the chat app"),
            message_chat.ChatAppAnswer(503, {"detail": "Agent list not known yet"}),
            message_chat.ChatAppAnswer(*final_answer),
        ]
    )

    rc, slept = _run_recurrence(
        "--recurrence-key",
        "update",
        "-m",
        "/update-self",
        clock_step=message_chat.NOT_READY_RETRY_WINDOW_SECONDS,
        post=post,
    )

    assert rc == expected_rc
    assert post.steps == []
    assert len(post.bodies) == 4
    assert all(body == post.bodies[0] for body in post.bodies)
    assert slept == [
        message_chat.DROPPED_RETRY_INTERVAL_SECONDS,
        message_chat.DROPPED_RETRY_INTERVAL_SECONDS,
        message_chat.NOT_READY_RETRY_INTERVAL_SECONDS,
    ]
    assert capsys.readouterr().out == json.dumps(final_answer[1]) + "\n"
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "status, body, expected_complaint",
    [
        (500, {"detail": "Internal Server Error"}, "Internal Server Error"),
        (403, {"detail": "Only a program in the workspace may call this"}, "may call"),
        (200, {"outcome": "deferred"}, "HTTP 200"),
    ],
    ids=["500", "403", "unknown-outcome"],
)
def test_a_recurrence_answer_with_no_outcome_the_script_knows_exits_one_with_nothing_on_stdout(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    status: int,
    body: dict[str, str],
    expected_complaint: str,
) -> None:
    fake_chat_app.answers = [(status, body)]

    rc, slept = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 1
    assert slept == []
    assert len(fake_chat_app.posted) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert expected_complaint in captured.err
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    "key", ["Update", "a/b", "", "u" * 129], ids=["upper-case", "slash", "empty", "129"]
)
def test_a_recurrence_key_the_script_cannot_accept_exits_one_and_sends_nothing(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    """1 and never argparse's 2, which means the chat app cannot take the call, and the caller gives
    the update a chat of its own."""
    rc, _ = _run_recurrence("--recurrence-key", key, "-m", "/update-self")

    assert rc == 1
    assert fake_chat_app.posted == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert repr(key) in captured.err
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_key_of_128_characters_is_sent_as_it_is(
    fake_chat_app: Any, fake_mngr: Path
) -> None:
    key = ("routine:a1-b2_c3.d4" * 7)[:128]
    fake_chat_app.answers = [(200, _STARTED_BODY)]

    rc, _ = _run_recurrence("--recurrence-key", key, "-m", "/run")

    assert rc == 0
    assert [path for path, _body in fake_chat_app.posted] == [
        f"/api/recurring-chats/{key}/recurrences"
    ]
    assert _mngr_calls(fake_mngr) == []


def test_the_scripts_rule_of_a_key_is_the_chat_apps_own() -> None:
    """The script keeps a copy of the chat app's rule, which it cannot import; were the two to differ,
    it would refuse a key the chat app takes, or send one the chat app refuses."""
    assert (
        message_chat.RECURRENCE_KEY_PATTERN.pattern,
        message_chat.RECURRENCE_KEY_PATTERN.flags,
    ) == (RECURRING_CHAT_KEY_PATTERN.pattern, RECURRING_CHAT_KEY_PATTERN.flags)


@pytest.mark.parametrize(
    "argv, complaint",
    [
        (["--recurrence-key", "update", _CHAT_ID, "-m", "x"], "takes no chat id"),
        (["--recurrence-key", "update", "--create", "-m", "x"], "are two modes"),
        (
            ["--recurrence-key", "update", "--browser-fleet", "-m", "x"],
            "does not apply to --recurrence-key",
        ),
        (
            ["--recurrence-key", "update", "--label", "novalue", "-m", "x"],
            "takes NAME=VALUE",
        ),
        (["--recurrence-key", "update"], "no message given"),
        # A recurrence's opening message is required, unlike a restart's message to follow it.
        (["--recurrence-key", "update", "--interrupt"], "no message given"),
    ],
    ids=[
        "chat-id",
        "create",
        "browser-fleet",
        "label",
        "no-message",
        "interrupt-no-message",
    ],
)
def test_an_argument_error_beside_a_recurrence_key_exits_one_and_sends_nothing(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    complaint: str,
) -> None:
    """2 would be read as a chat app that cannot take the call, and the caller would give the update
    a chat of its own."""
    with pytest.raises(SystemExit) as raised:
        message_chat.main(
            argv, stdin=_Tty(), clock=_FakeClock(0.0), sleep=lambda _: None
        )

    assert raised.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert complaint in captured.err
    assert fake_chat_app.posted == []
    assert _mngr_calls(fake_mngr) == []


@pytest.mark.parametrize(
    ("argv", "expected_status"),
    [
        (["--recurrence-key", "update", "--no-such-option", "-m", "x"], 1),
        (["--recurrence-key", "update", "-m", "x", "--name"], 1),
        (["--recurrence-key=update", "--no-such-option"], 1),
        (["--recurrence-key"], 1),
        # Without a key the parser's own complaints keep argparse's status.
        (["--no-such-option", "-m", "x"], 2),
        (["agent-1", "-m", "x", "--name"], 2),
    ],
    ids=[
        "key-and-unknown-option",
        "key-and-option-without-its-value",
        "key-with-equals-and-unknown-option",
        "key-without-its-value",
        "unknown-option",
        "option-without-its-value",
    ],
)
def test_a_complaint_of_the_parser_itself_beside_a_recurrence_key_exits_one_too(
    fake_chat_app: Any,
    fake_mngr: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    expected_status: int,
) -> None:
    """An option argparse does not know, or one given no value, is refused by the parser before the script
    reads the arguments. With a key among them it must still not exit 2, which the caller reads as a chat app
    that cannot take the call."""
    with pytest.raises(SystemExit) as raised:
        message_chat.main(
            argv, stdin=_Tty(), clock=_FakeClock(0.0), sleep=lambda _: None
        )

    assert raised.value.code == expected_status
    assert capsys.readouterr().out == ""
    assert fake_chat_app.posted == []
    assert _mngr_calls(fake_mngr) == []


def test_a_recurrence_answered_404_after_a_dropped_request_exits_one_with_nothing_on_stdout(
    fake_chat_app: Any, fake_mngr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dropped attempt may have started the recurrence, so 2, after which the caller gives the
    update a chat of its own, is never the answer once an attempt was dropped."""
    fake_chat_app.requests_left_to_drop = 1
    fake_chat_app.answers = [(404, {"detail": "Not Found"})]

    rc, _ = _run_recurrence("--recurrence-key", "update", "-m", "/update-self")

    assert rc == 1
    [(_, first_body), (_, second_body)] = fake_chat_app.posted
    assert first_body == second_body
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Not Found" in captured.err
    assert _mngr_calls(fake_mngr) == []
