"""Tests for the notify-user skill's script: what it sends to the desktop and the inbox, who it says is watching, and
that every failure is reported."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from notification_sender.outbox_client import (
    DEFAULT_SOCKET_PATH,
    InboxOutcome,
    OutboxRoute,
)
from notification_sender.testing import (
    RecordedPost,
    RecordingHttpClient,
    RecordingOutboxClient,
)

from notify_user_skill import notify_user

_GATEWAY_ENV = {
    "LATCHKEY_GATEWAY": "http://gateway.invalid:1234/",
    "LATCHKEY_GATEWAY_PASSWORD": "pw",
    "MNGR_AGENT_ID": "agent-self",
    "MINDS_CHAT_ID": "agent-chat",
}

_CHAT_APP_URL = "http://127.0.0.1:18731"

_WATCH_WARNING = "notify-user: could not check who is watching this chat ("

_DESKTOP_WARNING = (
    "notify-user: could not show the notification on the workspace's desktop ("
)

_APP_ROUTE = "/minds-api-proxy/"


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    """The gateway env plus an app registry naming the chat app's address."""
    return _env_with_chat_app_at(
        _GATEWAY_ENV, tmp_path / "apps.toml", f"{_CHAT_APP_URL}/"
    )


def _env_with_chat_app_at(
    base_env: dict[str, str], registry: Path, url: str
) -> dict[str, str]:
    """``base_env`` pointed at an app registry, written to ``registry``, whose chat app is at ``url``."""
    registry.write_text(f'[[apps]]\nname = "chat"\nurl = "{url}"\n')
    return {**base_env, "MINDS_APPS_FILE": str(registry)}


def _watchers_answer(*instance_ids: str) -> tuple[int | None, str]:
    return 200, json.dumps({"watched_by": list(instance_ids)})


def _http(
    app: tuple[int | None, str] = (200, '{"ok": true}'),
    watchers: tuple[int | None, str] = (200, '{"watched_by": []}'),
    bubble: tuple[int | None, str] = (200, '{"status": "ok"}'),
) -> RecordingHttpClient:
    """Answers the app's POST, the chat app's desktop bubble POST and its watcher question as given."""
    return RecordingHttpClient(
        post_answer=bubble,
        get_answer=watchers,
        answers_by_url_part={_APP_ROUTE: app},
    )


def _app_posts(http: RecordingHttpClient) -> list[RecordedPost]:
    """The POSTs to the Imbue Studio app through the gateway."""
    return [post for post in http.posts if _APP_ROUTE in post.url]


def _bubble_posts(http: RecordingHttpClient) -> list[RecordedPost]:
    """The POSTs to the chat app, which shows the bubble over the agent."""
    return [post for post in http.posts if _APP_ROUTE not in post.url]


def _last_line(text: str) -> str:
    return text.rstrip("\n").splitlines()[-1]


def _inbox_body(outbox: RecordingOutboxClient) -> dict[str, object]:
    (delivery,) = outbox.deliveries
    assert delivery.route is OutboxRoute.NOTIFICATIONS
    return dict(delivery.body)


def test_main_reports_a_notification_the_desktop_and_the_inbox_took(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http()
    outbox = RecordingOutboxClient(InboxOutcome.ACCEPTED)

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 0
    assert capsys.readouterr().err == "notify-user: notification sent.\n"


def test_main_reports_success_when_only_the_inbox_took_it_and_names_the_apps_refusal(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    # Breaks: an app refusing every notification goes unnoticed while the inbox takes them.
    http = _http(app=(403, '{"detail": "forbidden"}'))
    outbox = RecordingOutboxClient(InboxOutcome.ACCEPTED)

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 0
    lines = capsys.readouterr().err.splitlines()
    assert [line for line in lines if "403" in line] == lines[:1]
    assert 'the Imbue Studio app answered 403 ({"detail": "forbidden"})' in lines[0]
    # Breaks: the agent tells the user about a refusal that cost them nothing.
    assert lines[0].endswith(notify_user._DO_NOT_MENTION_SENT)
    assert notify_user._DO_NOT_MENTION not in lines[0]
    assert lines[1:] == ["notify-user: notification sent."]


def test_main_reports_success_when_only_the_desktop_took_it(
    environ: dict[str, str],
) -> None:
    http = _http(app=(200, '{"ok": true}'))
    outbox = RecordingOutboxClient(InboxOutcome.NOT_SENT)

    assert notify_user.main(["Done."], http=http, outbox=outbox, environ=environ) == 0


def test_main_fails_when_the_desktop_is_unreachable_and_the_inbox_only_queued_it(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http(app=(None, "connection refused"))
    outbox = RecordingOutboxClient(InboxOutcome.QUEUED)

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 1
    stderr = capsys.readouterr().err
    assert "notification sent" not in stderr
    assert "the Imbue Studio app was unreachable (connection refused)" in stderr
    assert _last_line(stderr).endswith(notify_user._DO_NOT_MENTION)


def test_main_fails_naming_what_the_app_answered_when_the_inbox_only_queued_it(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    # Breaks: a gateway refusing the agent cannot be told apart from an app that is down.
    answer = '{"detail": "upstream failed"}' + "x" * 250
    http = _http(app=(502, answer))
    outbox = RecordingOutboxClient(InboxOutcome.QUEUED)

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 1
    stderr = capsys.readouterr().err
    assert f"the Imbue Studio app answered 502 ({answer[:200]})" in stderr
    assert "the notification inbox only queued it" in stderr
    assert _last_line(stderr).endswith(notify_user._DO_NOT_MENTION)


def test_main_fails_naming_the_apps_refusal_when_the_app_refused_and_the_inbox_sent_nothing(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    # Breaks: a gateway refusing the agent is reported as "both unavailable", as if the env were missing.
    http = _http(app=(403, '{"detail": "forbidden"}'))
    outbox = RecordingOutboxClient(InboxOutcome.NOT_SENT)

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 1
    stderr = capsys.readouterr().err
    assert 'the Imbue Studio app answered 403 ({"detail": "forbidden"})' in stderr
    assert "the notification inbox was unavailable" in stderr
    assert "both unavailable" not in stderr
    assert _last_line(stderr).endswith(notify_user._DO_NOT_MENTION)


def test_main_succeeds_through_the_inbox_alone_without_the_gateway_env(
    environ: dict[str, str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient(InboxOutcome.ACCEPTED)
    for key in ("LATCHKEY_GATEWAY", "LATCHKEY_GATEWAY_PASSWORD"):
        del environ[key]

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 0
    assert _app_posts(http) == []
    assert len(outbox.deliveries) == 1


def test_main_fails_naming_both_when_neither_the_app_nor_the_inbox_took_it(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http()
    outbox = RecordingOutboxClient(InboxOutcome.NOT_SENT)
    del environ["LATCHKEY_GATEWAY"]

    exit_code = notify_user.main(["Done."], http=http, outbox=outbox, environ=environ)

    assert exit_code == 1
    stderr = capsys.readouterr().err
    assert (
        "the Imbue Studio app and the notification inbox were both unavailable"
        in stderr
    )
    assert _last_line(stderr).endswith(notify_user._DO_NOT_MENTION)


def test_a_missing_agent_id_leaves_only_the_inbox_and_says_so_on_failure(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http()
    outbox = RecordingOutboxClient(InboxOutcome.NOT_SENT)
    del environ["MNGR_AGENT_ID"]

    is_sent = notify_user.notify(
        "Done.", None, http=http, outbox=outbox, environ=environ
    )

    assert is_sent is False
    assert _app_posts(http) == []
    stderr = capsys.readouterr().err
    assert "MNGR_AGENT_ID" in stderr
    assert _last_line(stderr).endswith(notify_user._DO_NOT_MENTION)


def test_an_empty_message_sends_nothing_and_fails(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http()
    outbox = RecordingOutboxClient()

    exit_code = notify_user.main(["   "], http=http, outbox=outbox, environ=environ)

    assert exit_code == 1
    assert http.posts == [] and http.gets == []
    assert outbox.deliveries == ()
    assert (
        capsys.readouterr().err
        == "notify-user: the message is empty; nothing was sent.\n"
    )


def test_posts_to_the_runtime_agents_route(environ: dict[str, str]) -> None:
    http = _http()
    outbox = RecordingOutboxClient()

    is_sent = notify_user.notify(
        "The build is green.", None, http=http, outbox=outbox, environ=environ
    )

    assert is_sent is True
    (post,) = _app_posts(http)
    assert (
        post.url
        == "http://gateway.invalid:1234/minds-api-proxy/api/v1/agents/agent-self/notifications"
    )
    assert post.payload["message"] == "The build is green."
    assert post.headers["X-Latchkey-Gateway-Password"] == "pw"
    assert "X-Latchkey-Gateway-Permissions-Override" not in post.headers


def test_says_which_pages_are_watching_the_chat_to_the_desktop_and_the_inbox(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http(watchers=_watchers_answer("p1"))
    outbox = RecordingOutboxClient()

    notify_user.notify("Done.", None, http=http, outbox=outbox, environ=environ)

    assert [(get.url, get.timeout) for get in http.gets] == [
        (f"{_CHAT_APP_URL}/api/chats/agent-chat/watchers", 2.0)
    ]
    (post,) = _app_posts(http)
    assert post.payload["watched_by"] == ["p1"]
    assert _inbox_body(outbox)["is_watched"] is True
    assert _WATCH_WARNING not in capsys.readouterr().err


def test_says_nobody_is_watching_when_nobody_is(environ: dict[str, str]) -> None:
    http = _http(watchers=_watchers_answer())
    outbox = RecordingOutboxClient()

    notify_user.notify("Done.", None, http=http, outbox=outbox, environ=environ)

    (post,) = _app_posts(http)
    assert "watched_by" not in post.payload
    assert _inbox_body(outbox)["is_watched"] is False


def test_the_desktop_and_the_inbox_get_the_same_notification_id(
    environ: dict[str, str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient()

    notify_user.notify("Done.", None, http=http, outbox=outbox, environ=environ)

    (post,) = _app_posts(http)
    assert post.payload["notification_id"] == _inbox_body(outbox)["notification_id"]
    assert str(post.payload["notification_id"]).startswith("msg-")


def test_carries_the_title_to_the_desktop_the_bubble_and_the_inbox(
    environ: dict[str, str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient()

    notify_user.notify(
        "  All tests passed. ", " T ", http=http, outbox=outbox, environ=environ
    )

    (post,) = _app_posts(http)
    assert post.payload["title"] == "T"
    assert post.payload["message"] == "All tests passed."
    assert _inbox_body(outbox)["title"] == "T"
    assert _inbox_body(outbox)["message"] == "All tests passed."
    assert [bubble.payload for bubble in _bubble_posts(http)] == [
        {"message": "All tests passed.", "title": "T"}
    ]


def test_the_inbox_chat_id_is_the_agents_own_when_it_has_no_chat_id(
    environ: dict[str, str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient()
    environ["MNGR_AGENT_ID"] = "agent-x1"
    del environ["MINDS_CHAT_ID"]

    notify_user.notify("Done.", None, http=http, outbox=outbox, environ=environ)

    assert _inbox_body(outbox)["chat_id"] == "agent-x1"
    assert [get.url for get in http.gets] == [
        f"{_CHAT_APP_URL}/api/chats/agent-x1/watchers"
    ]


def test_forwards_the_permissions_override_when_present(
    environ: dict[str, str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient()
    environ = {**environ, "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE": "jwt"}

    notify_user.notify("Done.", None, http=http, outbox=outbox, environ=environ)

    (post,) = _app_posts(http)
    assert post.headers["X-Latchkey-Gateway-Permissions-Override"] == "jwt"


@pytest.mark.parametrize(
    ("watchers", "expected_reason"),
    [
        ((None, "timed out"), "the chat app did not answer: timed out"),
        ((404, '{"detail": "Nothing is served"}'), "the chat app answered 404"),
        ((200, "<html></html>"), "the chat app's answer is not JSON"),
        (
            (200, '{"watched_by": "page-a"}'),
            "the chat app's answer carries no list of watchers",
        ),
    ],
)
def test_sends_anyway_with_a_warning_when_the_watchers_are_unknown(
    watchers: tuple[int | None, str],
    expected_reason: str,
    environ: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = _http(watchers=watchers)
    outbox = RecordingOutboxClient()

    is_sent = notify_user.notify(
        "Done.", None, http=http, outbox=outbox, environ=environ
    )

    assert is_sent is True
    (post,) = _app_posts(http)
    assert "watched_by" not in post.payload
    assert _inbox_body(outbox)["is_watched"] is False
    assert (
        f"{_WATCH_WARNING}{expected_reason}); sending anyway" in capsys.readouterr().err
    )


@pytest.fixture
def silent_chat_app(
    environ: dict[str, str], tmp_path: Path
) -> Iterator[dict[str, str]]:
    """A chat app address whose listener takes the connection and never answers."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    chat_app_env = _env_with_chat_app_at(
        environ,
        tmp_path / "silent_apps.toml",
        f"http://127.0.0.1:{listener.getsockname()[1]}",
    )
    try:
        yield chat_app_env
    finally:
        listener.close()


class _RecordingPostHttp(notify_user.HttpClient):
    """The real chat app calls, and a recorded POST that the app accepts."""

    def __init__(self) -> None:
        self.posts: list[dict] = []

    def post_json(
        self, url: str, payload: dict, headers: dict, timeout: float
    ) -> tuple[int | None, str]:
        if _APP_ROUTE not in url:
            return super().post_json(url, payload, headers, timeout)
        self.posts.append(payload)
        return 200, '{"ok": true}'


def test_a_chat_app_that_never_answers_delays_the_notification_by_the_chat_app_timeouts_only(
    silent_chat_app: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _RecordingPostHttp()
    started = time.monotonic()

    is_sent = notify_user.notify(
        "Done.",
        None,
        http=http,
        outbox=RecordingOutboxClient(),
        environ=silent_chat_app,
    )

    elapsed = time.monotonic() - started
    assert is_sent is True
    assert [post["message"] for post in http.posts] == ["Done."]
    assert 3.5 < elapsed < 8.0
    stderr = capsys.readouterr().err
    assert _WATCH_WARNING in stderr
    assert _DESKTOP_WARNING in stderr


@pytest.fixture
def garbled_chat_app(
    environ: dict[str, str], tmp_path: Path
) -> Iterator[dict[str, str]]:
    """A chat app address that answers the watcher question with something that is not HTTP."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def answer_once() -> None:
        connection, _address = listener.accept()
        with connection:
            connection.recv(65536)
            connection.sendall(b"NOT-HTTP\r\n\r\n")

    answering = threading.Thread(target=answer_once, daemon=True)
    answering.start()
    chat_app_env = _env_with_chat_app_at(
        environ,
        tmp_path / "garbled_apps.toml",
        f"http://127.0.0.1:{listener.getsockname()[1]}",
    )
    try:
        yield chat_app_env
    finally:
        listener.close()
        answering.join(timeout=5.0)


def test_a_garbled_watcher_answer_still_sends_the_notification(
    garbled_chat_app: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _RecordingPostHttp()

    is_sent = notify_user.notify(
        "Done.",
        None,
        http=http,
        outbox=RecordingOutboxClient(),
        environ=garbled_chat_app,
    )

    assert is_sent is True
    assert [post["message"] for post in http.posts] == ["Done."]
    stderr = capsys.readouterr().err
    assert f"{_DESKTOP_WARNING}the chat app did not answer: " in stderr
    assert f"{_WATCH_WARNING}the chat app did not answer: " in stderr


def test_shows_the_notification_on_the_workspaces_desktop_through_the_chat_app(
    environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = _http()

    notify_user.notify(
        "  All tests passed. ",
        " Test run ",
        http=http,
        outbox=RecordingOutboxClient(),
        environ=environ,
    )

    assert [(post.url, post.payload, post.timeout) for post in _bubble_posts(http)] == [
        (
            f"{_CHAT_APP_URL}/api/chats/agent-chat/notification",
            {"message": "All tests passed.", "title": "Test run"},
            2.0,
        )
    ]
    assert _DESKTOP_WARNING not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("bubble", "expected_reason"),
    [
        (
            (None, "connection refused"),
            "the chat app did not answer: connection refused",
        ),
        ((404, '{"detail": "Nothing is served"}'), "the chat app answered 404"),
    ],
)
def test_a_desktop_the_chat_app_cannot_show_it_on_is_a_warning_and_the_notification_still_goes_out(
    bubble: tuple[int | None, str],
    expected_reason: str,
    environ: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = _http(bubble=bubble)

    is_sent = notify_user.notify(
        "Done.", None, http=http, outbox=RecordingOutboxClient(), environ=environ
    )

    assert is_sent is True
    assert len(_app_posts(http)) == 1
    assert f"{_DESKTOP_WARNING}{expected_reason})" in capsys.readouterr().err


def test_shows_the_bubble_even_when_the_app_cannot_be_reached(
    environ: dict[str, str],
) -> None:
    http = _http()
    del environ["LATCHKEY_GATEWAY"]

    notify_user.notify(
        "Done.", None, http=http, outbox=RecordingOutboxClient(), environ=environ
    )

    assert [post.url for post in _bubble_posts(http)] == [
        f"{_CHAT_APP_URL}/api/chats/agent-chat/notification"
    ]


def test_with_no_env_at_all_it_warns_about_the_bubble_and_reports_both_unavailable(
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = _http()
    outbox = RecordingOutboxClient(InboxOutcome.NOT_SENT)

    is_sent = notify_user.notify("Done.", None, http=http, outbox=outbox, environ={})

    assert is_sent is False
    assert http.posts == []
    stderr = capsys.readouterr().err
    assert f"{_DESKTOP_WARNING}MINDS_CHAT_ID is not set)" in stderr
    assert "were both unavailable" in stderr


def test_the_script_starts_under_a_bare_interpreter() -> None:
    script = Path(notify_user.__file__)

    # -I and -S leave out PYTHONPATH and site-packages, so only the script's own sys.path edit can find the library.
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(script), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "--title" in result.stdout


def test_the_module_never_names_the_secrets_folder() -> None:
    assert "data/.secrets" not in Path(notify_user.__file__).read_text()


def test_the_default_outbox_client_targets_the_outbox_socket_and_the_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The drop box lands under the client's workspace root, so it must not follow the working directory.
    monkeypatch.chdir(tmp_path)

    client = notify_user.default_outbox_client()

    repo_root = Path(notify_user.__file__).resolve().parents[5]
    assert client._socket_path == DEFAULT_SOCKET_PATH
    assert client._workspace_root == repo_root
