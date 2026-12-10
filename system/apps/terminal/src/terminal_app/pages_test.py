import html
import json
import re
from pathlib import Path

import pytest
from app_manifest.testing import assert_document_policy_admits_page
from flask.testing import FlaskClient
from imbue.app_sdk.app_testing import (
    CROSS_SITE_FETCH_HEADERS,
    assert_api_schema_describes_app,
    assert_request_guard_refuses_unknown_provenance,
)
from workspace_themes.contract import STANDARD_THEME_ID, TERMINAL_TOKENS

from terminal_app.data_types import TerminalPaths
from terminal_app.errors import (
    TerminalAppError,
    TerminalStoreError,
    TerminalStoreVersionError,
    TmuxCommandError,
    UnknownSessionPageError,
)
from terminal_app.pages import (
    NEW_PATH,
    AgentFix,
    PageConfig,
    SessionPage,
    page_failure,
    render_page,
)
from terminal_app.primitives import VIEWER_ARGUMENT, TerminalTitle, TmuxSessionName
from terminal_app.pty_page import PTY_PAGE_SCRIPT
from terminal_app.sessions import TmuxSessionSource
from terminal_app.store import JsonTerminalSessionStore
from terminal_app.testing import (
    DEFAULT_TEST_WORKDIR,
    TEST_APP_CONTRACT_SOURCE,
    TEST_PTY_LABEL,
    TEST_SESSION_COMMAND,
    FakeTmux,
    build_pages_test_client,
    make_terminal_record,
    make_tmux_session,
    write_registry_labels,
)
from terminal_app.tmux import SubprocessTmux


def _config_of(page_html: str) -> dict[str, object]:
    start = page_html.index('id="terminal-config">') + len('id="terminal-config">')
    end = page_html.index("</script>", start)
    return json.loads(page_html[start:end])


def test_the_wrapper_page_frames_the_session_with_the_ptys_origin_label(
    pages_client: FlaskClient,
    fake_tmux: FakeTmux,
    session_store: JsonTerminalSessionStore,
) -> None:
    fake_tmux.set_sessions([make_tmux_session("terminal-2", "$5")])
    session_store.save_record(
        make_terminal_record("terminal-2", "Build", "/srv", session_id="$5")
    )

    response = pages_client.get("/?session=terminal-2")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert "<title>Build</title>" in response.text
    assert _config_of(response.text) == {
        "session": "terminal-2",
        "page": {
            "name": "terminal-2",
            "title": "Build",
            "pty_path": "/?arg=_&arg=session&arg=terminal-2&arg=%2Fsrv",
            "pty_label": TEST_PTY_LABEL,
        },
    }


def test_the_wrapper_page_is_served_under_a_policy_admitting_its_inline_script_and_the_pty_frame(
    pages_client: FlaskClient,
) -> None:
    page = pages_client.get("/")
    assert page.status_code == 200
    assert_document_policy_admits_page(page)
    assert "frame-src http: https:" in page.headers["Content-Security-Policy"]


def test_the_bare_root_carries_no_session(pages_client: FlaskClient) -> None:
    response = pages_client.get("/")

    assert response.status_code == 200
    config = _config_of(response.text)
    assert config["session"] is None
    assert config["page"] is None
    assert "<title>Terminal</title>" in response.text


def test_an_unregistered_pty_leaves_the_label_empty(
    session_source: TmuxSessionSource, fake_tmux: FakeTmux, tmp_path: Path
) -> None:
    registry_path = write_registry_labels(tmp_path / "apps.toml", {})
    client = build_pages_test_client(
        session_source, registry_path, tmp_path / "app_contract.js", []
    )
    fake_tmux.set_sessions([make_tmux_session("terminal-3", "$3")])

    page = client.get("/?session=terminal-3")
    session = client.get("/api/sessions/terminal-3")

    assert page.status_code == 200
    config = _config_of(page.text)
    assert config["page"] == {
        "name": "terminal-3",
        "title": "Terminal 3",
        "pty_path": "/?arg=_&arg=session&arg=terminal-3&arg=",
        "pty_label": "",
    }
    assert session.json == config["page"]


def _failure_page_parts(page_html: str) -> tuple[str, str, bool, dict[str, object]]:
    """The failure page's sentence, its "See details" text, whether it offers Try again, and what its buttons through
    the shell read (``agent_fix``, ``is_help_owed``)."""
    message = html.unescape(page_html.split('<p class="failure-message">', 1)[1].split("</p>", 1)[0])
    details = html.unescape(page_html.split("<pre>", 1)[1].split("</pre>", 1)[0])
    is_retryable = '<button type="button" data-action="retry">' in page_html
    start = page_html.index('id="terminal-failure">') + len('id="terminal-failure">')
    shell_buttons = json.loads(page_html[start : page_html.index("</script>", start)])
    return message, details, is_retryable, shell_buttons


def test_a_window_on_a_name_that_cannot_be_a_session_gets_a_page_saying_so(pages_client: FlaskClient) -> None:
    response = pages_client.get("/?session=a.b")

    assert response.status_code == 404
    assert response.mimetype == "text/html"
    message, details, is_retryable, shell_buttons = _failure_page_parts(response.text)
    assert message == "There is no terminal named a.b. Open a terminal from the launcher."
    assert details == "no terminal has the name 'a.b'"
    assert (is_retryable, shell_buttons) == (False, {"agent_fix": None, "is_help_owed": False})
    # The page's own refresh reads the same refusal as JSON.
    assert "no terminal has the name" in pages_client.get("/api/sessions/a.b").get_json()["detail"]


def test_a_window_whose_saved_terminals_cannot_be_read_offers_to_ask_an_agent(
    pages_client: FlaskClient, session_store: JsonTerminalSessionStore
) -> None:
    session_store.store_path.parent.mkdir(parents=True, exist_ok=True)
    session_store.store_path.write_text("{not json")

    response = pages_client.get("/?session=terminal-1")

    assert response.status_code == 500
    # The buttons are wired by the page's inline scripts, which run only if the policy admits them.
    assert_document_policy_admits_page(response)
    message, details, is_retryable, shell_buttons = _failure_page_parts(response.text)
    assert message == "This workspace's saved terminals can't be read, so terminals can't open."
    assert "is not valid JSON" in details
    assert is_retryable is False
    agent_fix = shell_buttons["agent_fix"]
    assert isinstance(agent_fix, dict) and agent_fix["details"] == details
    assert shell_buttons["is_help_owed"] is True


def test_a_window_whose_saved_terminals_are_from_a_newer_version_says_so(
    pages_client: FlaskClient, session_store: JsonTerminalSessionStore
) -> None:
    session_store.store_path.parent.mkdir(parents=True, exist_ok=True)
    session_store.store_path.write_text('{"version": 2, "sessions": []}')

    response = pages_client.get("/?session=terminal-1")

    message, details, _is_retryable, shell_buttons = _failure_page_parts(response.text)
    assert message == (
        "This workspace's saved terminals were written by a newer version of the workspace's software "
        "(for example before an update was rolled back), so terminals can't open."
    )
    assert "written by a newer version of the app" in details
    agent_fix = shell_buttons["agent_fix"]
    assert isinstance(agent_fix, dict) and agent_fix["details"] == details


def test_a_window_while_tmux_cannot_run_asks_to_try_again(
    session_store: JsonTerminalSessionStore, terminal_paths: TerminalPaths, tmp_path: Path
) -> None:
    source = TmuxSessionSource(
        tmux=SubprocessTmux(tmux_executable=str(tmp_path / "no-tmux-here")),
        store=session_store,
        agent_session_prefix="mngr-",
        default_workdir=DEFAULT_TEST_WORKDIR,
        sessions_dir=terminal_paths.sessions_dir,
        session_command=TEST_SESSION_COMMAND,
    )
    client = build_pages_test_client(source, write_registry_labels(tmp_path / "apps.toml", {}), tmp_path / "c.js", [])

    page = client.get("/?session=terminal-1")
    launch = client.post("/new", json={})

    message, details, is_retryable, shell_buttons = _failure_page_parts(page.text)
    assert message == "Terminals aren't responding in this workspace right now. Try again in a moment."
    assert "cannot run" in details
    assert (is_retryable, shell_buttons) == (True, {"agent_fix": None, "is_help_owed": False})
    # A launch is answered to the shell, as JSON.
    assert "cannot run" in launch.get_json()["detail"]


@pytest.mark.parametrize(
    "error",
    [
        UnknownSessionPageError("no terminal has the name 'a.b'"),
        TmuxCommandError("tmux did not finish list-sessions within 5.0s"),
        TerminalStoreVersionError("written by a newer version of the app"),
        TerminalStoreError("is not valid JSON"),
        TerminalAppError("unexpected"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_every_failure_page_that_owes_help_hands_an_agent_the_raw_reason(error: TerminalAppError) -> None:
    failure = page_failure(error, "terminal-1")

    if failure.is_help_owed:
        assert failure.agent_fix is not None and failure.agent_fix.details == str(error)
    else:
        assert failure.agent_fix is None


def test_the_fallback_failure_page_asks_an_agent_about_the_terminal_it_could_not_open() -> None:
    assert page_failure(TerminalAppError("unexpected"), "terminal-1").agent_fix == AgentFix(
        what_failed="The terminal terminal-1 couldn't be opened", details="unexpected"
    )


def test_new_allocates_a_terminal_in_the_posted_workdir_and_answers_its_page_path(
    pages_client: FlaskClient, fake_tmux: FakeTmux
) -> None:
    fake_tmux.set_sessions([make_tmux_session("terminal-1", "$1")])

    # The shell's envelope fields ride beside the param and are ignored.
    response = pages_client.post(
        "/new",
        json={
            "workdir": "/srv",
            "client_id": "client-1",
            "desktop_id": "home",
            "window_path": "/",
        },
    )

    assert response.status_code == 200
    assert response.json == {"path": "/?session=terminal-2"}
    assert fake_tmux.session_names() == ["terminal-1", "terminal-2"]
    assert fake_tmux.creates()[0][:6] == [
        "new-session",
        "-d",
        "-s",
        "terminal-2",
        "-c",
        "/srv",
    ]


@pytest.mark.parametrize("body", [{}, {"workdir": ""}], ids=["absent", "empty"])
def test_new_without_a_workdir_starts_in_the_default_one(
    pages_client: FlaskClient, fake_tmux: FakeTmux, body: dict[str, str]
) -> None:
    response = pages_client.post("/new", json=body)

    assert response.status_code == 200
    assert response.json == {"path": "/?session=terminal-1"}
    assert fake_tmux.creates()[0][:6] == [
        "new-session",
        "-d",
        "-s",
        "terminal-1",
        "-c",
        DEFAULT_TEST_WORKDIR,
    ]


def test_new_refuses_a_bad_workdir_with_a_detail_body(
    pages_client: FlaskClient,
) -> None:
    response = pages_client.post("/new", json={"workdir": "x" * 2000})

    assert response.status_code == 400
    assert "workdir" in response.get_json()["detail"]


@pytest.mark.parametrize("body", [[], "text", None], ids=["array", "string", "nothing"])
def test_new_refuses_a_body_that_is_not_a_json_object(
    pages_client: FlaskClient, body: object
) -> None:
    response = (
        pages_client.post("/new", json=body)
        if body is not None
        else pages_client.post("/new", data="")
    )

    assert response.status_code == 400
    assert "JSON object" in response.get_json()["detail"]


def test_new_is_a_post_and_a_get_of_it_is_refused(
    pages_client: FlaskClient, fake_tmux: FakeTmux
) -> None:
    response = pages_client.get("/new")

    assert response.status_code == 405
    assert fake_tmux.creates() == []


def test_new_answers_a_detail_body_when_tmux_refuses(
    pages_client: FlaskClient, fake_tmux: FakeTmux
) -> None:
    fake_tmux.refuse_creates()

    response = pages_client.post("/new", json={})

    assert response.status_code == 500
    assert "could not create session" in response.get_json()["detail"]


def test_the_session_api_answers_what_the_page_refreshes_from(
    pages_client: FlaskClient, fake_tmux: FakeTmux
) -> None:
    fake_tmux.set_sessions([make_tmux_session("terminal-3", "$3")])

    response = pages_client.get("/api/sessions/terminal-3")

    assert response.status_code == 200
    assert response.json == {
        "name": "terminal-3",
        "title": "Terminal 3",
        "pty_path": "/?arg=_&arg=session&arg=terminal-3&arg=",
        "pty_label": TEST_PTY_LABEL,
    }


def test_health_answers(pages_client: FlaskClient) -> None:
    assert pages_client.get("/api/health").json == {"status": "ok"}


def test_a_window_closed_post_names_the_terminal_the_window_showed_and_answers_no_content(
    pages_client: FlaskClient, window_closed_posts: list[TmuxSessionName | None]
) -> None:
    response = pages_client.post(
        "/api/window-closed",
        json={
            "path": "/?session=terminal-1",
            "window_id": "win-0000000000000001",
            "desktop_id": "home",
        },
    )

    assert response.status_code == 204
    assert window_closed_posts == [TmuxSessionName("terminal-1")]


def test_a_window_closed_post_that_names_no_terminal_still_asks_for_a_sweep(
    pages_client: FlaskClient, window_closed_posts: list[TmuxSessionName | None]
) -> None:
    # A path naming no session and a path naming something no session can be called: each brings a sweep and
    # marks nothing.
    nameless = pages_client.post(
        "/api/window-closed",
        json={
            "path": "/new?workdir=%2Fsrv",
            "window_id": "win-0000000000000001",
            "desktop_id": "home",
        },
    )
    odd_name = pages_client.post(
        "/api/window-closed",
        json={
            "path": "/?session=not%20a%20name",
            "window_id": "win-0000000000000002",
            "desktop_id": "home",
        },
    )

    assert [r.status_code for r in (nameless, odd_name)] == [204, 204]
    assert window_closed_posts == [None, None]


def test_a_window_closed_post_of_another_shape_is_refused_and_brings_no_sweep(
    pages_client: FlaskClient, window_closed_posts: list[TmuxSessionName | None]
) -> None:
    # A body of another shape than the shell's hint, a hint missing its window, and no JSON at all: each is a 400.
    odd_shape = pages_client.post("/api/window-closed", json=["/?session=terminal-1"])
    partial = pages_client.post(
        "/api/window-closed", json={"path": "/?session=terminal-1"}
    )
    not_json = pages_client.post(
        "/api/window-closed", data="terminal-1", content_type="text/plain"
    )

    assert [r.status_code for r in (odd_shape, partial, not_json)] == [400, 400, 400]
    assert "JSON object" in odd_shape.get_json()["detail"]
    assert "window_id" in partial.get_json()["detail"]
    assert window_closed_posts == []


def test_the_app_contract_module_is_served_from_the_terminals_own_origin(
    pages_client: FlaskClient,
) -> None:
    response = pages_client.get("/_static/app_contract.js")

    assert response.status_code == 200
    assert response.mimetype == "text/javascript"
    assert response.text == TEST_APP_CONTRACT_SOURCE
    assert 'import("/_static/app_contract.js")' in pages_client.get("/").text


def test_the_wrapper_links_the_page_kit_stylesheet_its_own_origin_serves(
    pages_client: FlaskClient, tmp_path: Path
) -> None:
    # The fixture's contract module is built into tmp_path, where the shell's build puts the page kit beside it.
    (tmp_path / "workspace_theme.css").write_text(":root { --page-kit: 1; }")

    page_html = pages_client.get("/").text
    stylesheet_hrefs = re.findall(r'<link rel="stylesheet" href="([^"]*)"', page_html)
    stylesheet = pages_client.get(stylesheet_hrefs[0])

    assert len(stylesheet_hrefs) == 1
    assert stylesheet.status_code == 200
    assert stylesheet.mimetype == "text/css"
    assert stylesheet.text == ":root { --page-kit: 1; }"


def test_the_wrapper_hands_the_pty_frames_input_reports_up_to_the_shell(
    pages_client: FlaskClient,
) -> None:
    """Typing happens in the pty frame, on another origin, so the wrapper's own contract never sees it: the pty page
    reports it as ``shell:input``, and the wrapper forwards exactly that type from its frame to the shell (the
    multiplayer spec, section 4.3)."""
    assert 'window.parent.postMessage({ type: "shell:input" }, "*")' in PTY_PAGE_SCRIPT
    assert (
        "window.addEventListener(type, reportInput, { capture: true, passive: true })"
        in PTY_PAGE_SCRIPT
    )
    wrapper = pages_client.get("/?session=terminal-1").text
    assert (
        'event.source === frame.contentWindow && data.type === "shell:input"' in wrapper
    )
    assert 'window.parent.postMessage({ type: "shell:input" }, "*")' in wrapper


def test_the_wrapper_attaches_the_pty_as_a_viewer_when_the_shell_says_the_window_is_viewed(
    pages_client: FlaskClient,
) -> None:
    """A window viewed on somebody else's desktop (the multiplayer spec, section 8.3) frames the pty with the viewer
    argument the session script reads as a read-only attach that never sizes the window, and attaches again the
    other way when the shell's word changes."""
    wrapper = pages_client.get("/?session=terminal-1").text
    assert "onHandshake: (handshake) => {\n            takeViewing(handshake.isViewing);" in wrapper
    assert f'(isViewing ? "&arg={VIEWER_ARGUMENT}" : "")' in wrapper


def test_a_framed_wrapper_holds_its_first_pointing_of_the_pty_until_the_shells_handshake(
    pages_client: FlaskClient,
) -> None:
    """Pointed before the shell has said whether the window is viewed, a viewed terminal would attach as a full
    client and size its owner's window for a moment: while framed, the first pointing waits for the handshake (or
    gives up after a grace and attaches plainly); unframed, the page points at once."""
    wrapper = pages_client.get("/?session=terminal-1").text
    assert "let isHandshakeAwaited = window.parent !== window;" in wrapper
    assert "if (!isHandshakeAwaited) {\n        pointFrameAt(" in wrapper
    assert "const HANDSHAKE_GRACE_MS = 2000;" in wrapper
    assert "if (isHandshakeAwaited) {\n    setTimeout(() => {" in wrapper
    assert "}, HANDSHAKE_GRACE_MS);" in wrapper
    # The first handshake points the held frame even when it says the window is not viewed.
    assert "if (next === isViewing && !isFirstWord) return;" in wrapper


def test_a_missing_app_contract_module_says_the_shell_is_not_built(
    session_source: TmuxSessionSource, tmp_path: Path
) -> None:
    client = build_pages_test_client(
        session_source,
        tmp_path / "apps.toml",
        tmp_path / "missing" / "app_contract.js",
        [],
    )

    response = client.get("/_static/app_contract.js")

    assert response.status_code == 404
    assert "not built" in response.get_json()["detail"]


def test_render_page_keeps_a_script_closer_out_of_the_config_and_escapes_the_title() -> (
    None
):
    page = SessionPage(
        name=TmuxSessionName("terminal-1"),
        title=TerminalTitle("R&D <tests>"),
        pty_path="/?arg=_&arg=session&arg=terminal-1&arg=",
        pty_label="</script>",
    )
    page_html = render_page(
        PageConfig(session=TmuxSessionName("terminal-1"), page=page)
    )

    assert "<title>R&amp;D &lt;tests&gt;</title>" in page_html
    start = page_html.index('id="terminal-config">') + len('id="terminal-config">')
    raw_config = page_html[start : page_html.index("</script>", start)]
    assert "</script" not in raw_config
    assert json.loads(raw_config)["page"]["pty_label"] == "</script>"


def test_render_page_leaves_a_placeholders_text_in_the_title_alone() -> None:
    title = "__CONTRACT_PATH__ and __CONFIG__"
    page = SessionPage(
        name=TmuxSessionName("terminal-1"),
        title=TerminalTitle(title),
        pty_path="/?arg=session",
        pty_label="pty",
    )

    page_html = render_page(
        PageConfig(session=TmuxSessionName("terminal-1"), page=page)
    )

    assert f"<title>{title}</title>" in page_html
    start = page_html.index('id="terminal-config">') + len('id="terminal-config">')
    assert (
        json.loads(page_html[start : page_html.index("</script>", start)])["page"][
            "title"
        ]
        == title
    )
    assert 'import("/_static/app_contract.js")' in page_html


def test_the_page_follows_the_theme_contracts_terminal_palette_and_theme_ids() -> None:
    page_html = render_page(PageConfig(session=None, page=None))

    start = page_html.index("const THEME = ") + len("const THEME = ")
    theme = json.loads(page_html[start : page_html.index(";\n", start)])

    assert tuple(theme["paletteTokens"].values()) == TERMINAL_TOKENS
    assert theme["paletteTokens"]["brightWhite"] == "--term-ansi-15"
    assert theme["standard"] == STANDARD_THEME_ID
    assert re.fullmatch(theme["idPattern"], "windows-2000") is not None
    assert theme["bundlePrefix"] == "/_static/themes/"


def test_the_app_describes_its_api_the_way_its_manifest_says(
    pages_client: FlaskClient,
) -> None:
    assert_api_schema_describes_app(
        pages_client, Path(__file__).resolve().parents[2] / "app.toml"
    )


def test_a_page_of_another_origin_and_a_header_less_request_off_loopback_are_refused(
    pages_client: FlaskClient, fake_tmux: FakeTmux
) -> None:
    """The workspace's own browser is on loopback too, so the pages read a header-less request as the owner's only
    from loopback under a loopback Host, and never one its browser marks as another origin's (the request guard,
    imbue.app_sdk.request_guard): such a page cannot open a terminal."""
    assert_request_guard_refuses_unknown_provenance(pages_client, "GET", "/")
    cross_site = pages_client.post(NEW_PATH, json={}, headers=CROSS_SITE_FETCH_HEADERS)
    assert cross_site.status_code == 403
    assert fake_tmux.creates() == []
