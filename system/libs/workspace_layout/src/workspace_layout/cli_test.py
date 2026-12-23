"""Tests for the agent-facing ``workspace-layout`` command.

The shell they post to reads every op body as the real one does, so a body the shell would
refuse fails here too, with the 400 the real one answers.
"""

import json
import subprocess
import sys
from typing import Any

import pytest
from app_manifest.manifest import DefaultShortcut
from app_manifest.manifest import ShortcutMode
from app_manifest.primitives import AppUrl
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from app_manifest.registry import RegistryLaunchPath
from imbue.imbue_common.primitives import NonEmptyStr

from workspace_layout.answers import ClientActivitySummary
from workspace_layout.answers import InventoryClient
from workspace_layout.answers import InventoryDocument
from workspace_layout.answers import PoppedOutWindow
from workspace_layout.answers import ShortcutsOpAnswer
from workspace_layout.cli import EXIT_CONFLICT
from workspace_layout.cli import EXIT_ERROR
from workspace_layout.cli import EXIT_OK
from workspace_layout.cli import EXIT_POPPED_OUT
from workspace_layout.cli import RETIRED_VERBS
from workspace_layout.cli import LayoutCliContext
from workspace_layout.cli import app_name_argument
from workspace_layout.cli import run_layout_cli
from workspace_layout.cli import window_argument
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WindowId
from workspace_layout.records import ShortcutView
from workspace_layout.records import WindowView
from workspace_layout.shell_url import INVENTORY_ROUTE
from workspace_layout.shell_url import LAYOUT_OP_ROUTE
from workspace_layout.testing import FAKE_TIME
from workspace_layout.testing import LoopbackShell
from workspace_layout.testing import describe_op_body_problem
from workspace_layout.testing import desktop_answer
from workspace_layout.testing import fake_app
from workspace_layout.testing import fake_desktop
from workspace_layout.testing import fake_window

_CHAT_ID = "win-0000000000000001"
_FILES_ID = "win-0000000000000002"
_CHAT_WINDOW = fake_window(_CHAT_ID, "chat", "/?chat=agent-1", "Alice")
_FILES_WINDOW = fake_window(_FILES_ID, "files", "/notes/", "notes")


def _answer(windows: list[WindowView], window_id: str | None) -> dict[str, Any]:
    return desktop_answer(fake_desktop("home", windows), "c1", window_id)


def _json_documents(text: str) -> list[Any]:
    """Every JSON document in ``text``, one per read or shortcut write that printed on stdout."""
    decoder = json.JSONDecoder()
    documents: list[Any] = []
    rest = text.lstrip()
    while rest:
        document, end = decoder.raw_decode(rest)
        documents.append(document)
        rest = rest[end:].lstrip()
    return documents


# naming apps and windows


@pytest.mark.parametrize(
    ("spelling", "expected_hint"),
    [
        ("app:chat?instance=agent-1", "workspace-layout open chat --path <path>"),
        ("app:files", "workspace-layout open files"),
        ("chat:alice", 'show chat --path "/?chat=<chat-id>" --showing "/<chat-id>" --repoint /'),
        ("chat-terminal:alice", "back face of its chat"),
        ("terminal:terminal-3", 'open terminal --path "/?session=terminal-3"'),
        ("service:files", "workspace-layout open files"),
        ("service:browser?session=riley", '--path "/?session=riley"'),
        ("url:abcd1234", "workspace-layout open https://"),
        ("subagent:abcd", "page of the chat app"),
    ],
)
def test_the_retired_spellings_are_refused_with_the_form_to_use(
    spelling: str, expected_hint: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        app_name_argument(spelling)
    assert raised.value.code == EXIT_ERROR
    err = capsys.readouterr().err
    assert "give an app name and a path" in err and expected_hint in err
    with pytest.raises(SystemExit):
        window_argument(spelling)


@pytest.mark.parametrize("verb", sorted(RETIRED_VERBS))
def test_the_retired_verbs_are_refused_with_the_replacement(
    verb: str, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        run_layout_cli([verb, "win-0000000000000001", "--relative-to", "self"], layout_context)
    assert raised.value.code == EXIT_ERROR
    err = capsys.readouterr().err
    assert f"'{verb}' is not a desktop verb" in err and RETIRED_VERBS[verb] in err


@pytest.mark.parametrize("bad_name", ["Foo.Bar", "localhost", "agent-abc"])
def test_a_name_no_app_is_registered_under_is_refused_without_posting(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str], bad_name: str
) -> None:
    assert run_layout_cli(["show", bad_name, "--path", "/"], layout_context) == EXIT_ERROR
    assert "not registered" in capsys.readouterr().err
    assert loopback_shell.posted == []


def test_a_url_where_an_app_belongs_is_refused_by_name(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_layout_cli(["show", "https://example.com", "--path", "/"], layout_context)
    assert "is a URL: only 'open' takes one" in capsys.readouterr().err
    assert loopback_shell.posted == []


def test_a_window_off_its_rule_is_refused_by_the_shell_naming_it(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_layout_cli(["focus", "win 12"], layout_context) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "'focus' rejected (HTTP 400): bad focus arguments: args.window:" in err and "'win 12'" in err


# open


def test_open_waits_for_registration_then_posts_the_app_and_prints_the_window_id(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = _answer([_FILES_WINDOW], _FILES_ID)
    assert (
        run_layout_cli(
            ["open", "files", "--path", "/notes/", "--desktop", "Research", "--client", "c9"], layout_context
        )
        == EXIT_OK
    )
    assert loopback_shell.posted_ops() == [
        ("open", {"app": "files", "path": "/notes/", "desktop": "Research", "client": "c9"})
    ]
    captured = capsys.readouterr()
    assert captured.out == f"{_FILES_ID}\n"
    assert captured.err == f"opened window {_FILES_ID} (files at /notes/) on desktop home for client c1\n"


def test_open_of_a_launch_path_or_a_url_posts_the_launch_and_its_params(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    # The shell answers an open with the window's id whether it opened the window or focused the one
    # already at that path; both are printed alike.
    loopback_shell.op_answer = _answer([_CHAT_WINDOW], _CHAT_ID)
    assert (
        run_layout_cli(
            ["open", "terminal", "--launch", "new", "--param", "workdir=/data", "--if-present", "new"], layout_context
        )
        == 0
    )
    assert run_layout_cli(["open", "https://example.com/docs"], layout_context) == 0
    assert run_layout_cli(["open", "chat"], layout_context) == 0
    assert run_layout_cli(["open", "chat", "--minimized"], layout_context) == 0
    assert loopback_shell.posted_ops() == [
        ("open", {"app": "terminal", "launch": "new", "params": {"workdir": "/data"}, "if_present": "new"}),
        ("open", {"app": "screen", "launch": "browser", "params": {"url": "https://example.com/docs"}}),
        ("open", {"app": "chat"}),
        ("open", {"app": "chat", "minimized": True}),
    ]
    assert capsys.readouterr().out == f"{_CHAT_ID}\n" * 4


def test_open_beside_posts_the_window_it_pairs_with_and_says_so(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = _answer([_FILES_WINDOW], _FILES_ID)
    assert run_layout_cli(["open", "files", "--beside"], layout_context) == EXIT_OK
    assert run_layout_cli(["open", "files", "--beside", _CHAT_ID], layout_context) == EXIT_OK
    assert run_layout_cli(["open", "files", "--beside", "terminal"], layout_context) == EXIT_OK
    assert loopback_shell.posted_ops() == [
        ("open", {"app": "files", "beside": "self"}),
        ("open", {"app": "files", "beside": _CHAT_ID}),
        ("open", {"app": "files", "beside": "terminal"}),
    ]
    assert f"opened window {_FILES_ID} (files at /notes/) beside self on" in capsys.readouterr().err


def test_open_beside_refuses_minimized_and_the_shell_refuses_a_non_window(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_layout_cli(["open", "files", "--beside", "--minimized"], layout_context)
    assert "one or the other" in capsys.readouterr().err
    assert loopback_shell.posted == []
    assert run_layout_cli(["open", "files", "--beside", "not a window"], layout_context) == EXIT_ERROR
    assert "'open' rejected (HTTP 400): bad open arguments: args.beside:" in capsys.readouterr().err


def test_open_with_no_client_says_the_window_landed_for_nobody(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = desktop_answer(fake_desktop("home", [_CHAT_WINDOW]), None, _CHAT_ID)
    assert run_layout_cli(["open", "chat"], layout_context) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == f"{_CHAT_ID}\n"
    assert captured.err.endswith("on desktop home for no client (minimized everywhere)\n")


def test_open_arguments_are_refused_where_they_make_no_sense(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_layout_cli(["open", "files", "--path", "/notes/", "--launch", "new"], layout_context)
    assert "one or the other" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["open", "https://example.com", "--param", "url=x"], layout_context)
    assert "do not apply" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["open", "terminal", "--param", "novalue"], layout_context)
    assert "name=value" in capsys.readouterr().err
    assert loopback_shell.posted == []


def test_open_of_an_unregistered_app_fails_without_posting(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_layout_cli(["open", "nope"], layout_context) == EXIT_ERROR
    assert loopback_shell.posted == []
    assert "not registered" in capsys.readouterr().err


# show


def test_show_posts_the_page_and_what_counts_as_showing_it_and_prints_the_window_id(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = {**_answer([_FILES_WINDOW], _FILES_ID), "shown": "raised"}
    command = ["show", "files", "--path", "/notes/", "--showing", "/notes", "--showing", "/notes/?view"]
    assert run_layout_cli([*command, "--repoint", "/", "--client", "c9"], layout_context) == EXIT_OK
    assert run_layout_cli(["show", "files", "--path", "/a?view"], layout_context) == EXIT_OK
    assert loopback_shell.posted_ops() == [
        (
            "show",
            {
                "app": "files",
                "path": "/notes/",
                "showing": ["/notes", "/notes/?view"],
                "repoint": ["/"],
                "client": "c9",
            },
        ),
        ("show", {"app": "files", "path": "/a?view"}),
    ]
    captured = capsys.readouterr()
    assert captured.out == f"{_FILES_ID}\n" * 2
    assert f"raised window {_FILES_ID} (files at /notes/) on desktop home for client c1\n" in captured.err


@pytest.mark.parametrize(
    ("command", "fragment"),
    [
        (["open", "files", "--path", "notes"], "path: invalid window path 'notes': a path starts with a single '/'"),
        (["show", "files", "--path", "notes"], "path: invalid window path"),
        (["show", "files", "--path", "/a", "--showing", "a"], "showing.0: invalid window path"),
        (["show", "files", "--path", "/a", "--repoint", "/?x=1"], "repoint.0: invalid page"),
        (["navigate", "self", "notes"], "path: invalid window path"),
        (["place", "self", "--frame", "0,0,1.5,1"], "fractions in 0..1"),
        (["shortcut", "move", "docs", "open", "--cell=-1,0"], "cell.column"),
        (["focus", "self", "--client", "not/an/id"], "invalid client id"),
    ],
    ids=lambda value: " ".join(value) if isinstance(value, list) else value,
)
def test_a_value_off_its_rule_is_refused_by_the_shell_in_one_line_naming_the_argument(
    loopback_shell: LoopbackShell,
    layout_context: LayoutCliContext,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    fragment: str,
) -> None:
    assert run_layout_cli(command, layout_context) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "rejected (HTTP 400): bad " in err and fragment in err
    assert len(err.splitlines()) == 1


# the window verbs


def test_the_window_verbs_post_the_window_and_the_target(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = _answer([_CHAT_WINDOW], _CHAT_ID)
    assert run_layout_cli(["focus", _CHAT_ID], layout_context) == 0
    assert run_layout_cli(["minimize", "self", "--client", "c2"], layout_context) == 0
    assert run_layout_cli(["restore", "chat", "--desktop", "Research"], layout_context) == 0
    assert run_layout_cli(["maximize", "self"], layout_context) == 0
    assert run_layout_cli(["place", "self", "--state", "snapped-left"], layout_context) == 0
    assert run_layout_cli(["place", "chat", "--frame", "0,0,0.5,1"], layout_context) == 0
    assert run_layout_cli(["place", "chat", "--frame=-0.2,0.1,0.5,0.6"], layout_context) == 0
    assert run_layout_cli(["navigate", "self", "/?chat=agent-2"], layout_context) == 0
    assert run_layout_cli(["close", _CHAT_ID], layout_context) == 0
    assert loopback_shell.posted_ops() == [
        ("focus", {"window": _CHAT_ID}),
        ("minimize", {"window": "self", "client": "c2"}),
        ("restore", {"window": "chat", "desktop": "Research"}),
        ("maximize", {"window": "self"}),
        ("place", {"window": "self", "state": "SNAPPED_LEFT"}),
        ("place", {"window": "chat", "frame": {"x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0}}),
        ("place", {"window": "chat", "frame": {"x": -0.2, "y": 0.1, "width": 0.5, "height": 0.6}}),
        ("navigate", {"window": "self", "path": "/?chat=agent-2"}),
        ("close", {"window": _CHAT_ID}),
    ]
    err = capsys.readouterr().err
    assert f"focused window {_CHAT_ID} (chat at /?chat=agent-1) on desktop home for client c1" in err
    assert "placed window" in err and "as snapped-left" in err and "at frame 0,0,0.5,1" in err
    assert "pointed window" in err and "at /?chat=agent-2" in err


def test_the_verbs_whose_arguments_take_force_send_it_and_the_rest_accept_it_unsent(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext
) -> None:
    loopback_shell.op_answer = _answer([_CHAT_WINDOW], _CHAT_ID)
    for argv in (
        ["minimize", "self", "--force"],
        ["place", "chat", "--state", "snapped-left", "--force"],
        ["open", "files", "--beside", "--force"],
        ["focus", "self", "--force"],
        ["refresh", "--app", "files", "--force"],
    ):
        assert run_layout_cli(argv, layout_context) == EXIT_OK
    assert loopback_shell.posted_ops() == [
        ("minimize", {"window": "self", "force": True}),
        ("place", {"window": "chat", "state": "SNAPPED_LEFT", "force": True}),
        ("open", {"app": "files", "beside": "self", "force": True}),
        ("focus", {"window": "self", "force": True}),
        ("refresh", {"app": "files"}),
    ]


def test_a_popped_out_window_refusal_exits_4_and_says_force_overrides_it(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_refusal = (423, {"detail": "Window win-0000000000000001 is popped out into its own window"})

    assert run_layout_cli(["restore", _CHAT_ID], layout_context) == EXIT_POPPED_OUT

    err = capsys.readouterr().err
    assert "'restore' refused (HTTP 423): Window win-0000000000000001 is popped out" in err
    assert "--force overrides it" in err


@pytest.mark.parametrize(
    ("argv", "notes", "expected"),
    [
        pytest.param(
            ["focus", "self"],
            {"is_raised_in_own_window": True},
            f"focused window {_CHAT_ID} (chat at /?chat=agent-1) on desktop home for client c1 "
            "(raised in its own window: the user popped it out, so it stays there)",
            id="raised",
        ),
        pytest.param(
            ["maximize", "self", "--force"],
            {"is_brought_back": True},
            "(brought back from its own window)",
            id="brought-back",
        ),
        pytest.param(
            ["open", "files", "--beside"],
            {"unpaired_beside": _CHAT_ID},
            f"opened window {_CHAT_ID} (chat at /?chat=agent-1) on desktop home for client c1 "
            f"(not paired beside {_CHAT_ID}: the user popped it out",
            id="unpaired",
        ),
        pytest.param(
            ["open", "files", "--beside"],
            {"is_raised_in_own_window": True},
            f"opened window {_CHAT_ID} (chat at /?chat=agent-1) on desktop home for client c1 "
            "(raised in its own window: the user popped it out, so it stays there)",
            id="found-raised-not-paired",
        ),
        pytest.param(
            ["open", "files"],
            {"has_no_desktop_window": True},
            "(client c1 has no desktop window open, only popped-out ones; the window is there when one opens)",
            id="no-desktop-window",
        ),
    ],
)
def test_the_summary_notes_what_the_shell_did_about_a_popped_out_window(
    loopback_shell: LoopbackShell,
    layout_context: LayoutCliContext,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    notes: dict[str, Any],
    expected: str,
) -> None:
    loopback_shell.op_answer = {**_answer([_CHAT_WINDOW], _CHAT_ID), **notes}

    assert run_layout_cli(argv, layout_context) == EXIT_OK

    assert expected in capsys.readouterr().err


def test_close_names_a_window_the_answer_no_longer_lists_by_its_id_alone(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    # The desktop the shell answers a close with has the window gone, so the summary has only its id to give.
    loopback_shell.op_answer = _answer([], _CHAT_ID)
    assert run_layout_cli(["close", _CHAT_ID], layout_context) == 0
    assert capsys.readouterr().err == f"closed window {_CHAT_ID} on desktop home for client c1\n"


def test_place_and_the_cell_flags_check_their_text_forms(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_layout_cli(["place", "self"], layout_context)
    assert "exactly one of" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["place", "self", "--state", "maximized", "--frame", "0,0,1,1"], layout_context)
    assert "exactly one of" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["place", "self", "--frame", "0,0,1"], layout_context)
    assert "a frame is 'x,y,width,height' in fractions, not '0,0,1'" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["place", "self", "--frame", "0,0,half,1"], layout_context)
    assert "a frame is 'x,y,width,height'" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_layout_cli(["shortcut", "move", "docs", "open", "--cell", "1.5,0"], layout_context)
    assert "a cell is 'column,row', not '1.5,0'" in capsys.readouterr().err
    assert loopback_shell.posted == []


def test_the_retired_zone_flag_names_the_state_flag(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_layout_cli(["place", "self", "--zone", "left"], layout_context)
    err = capsys.readouterr().err
    assert "--zone is retired" in err and "--state (snapped-left, snapped-right, maximized, fullscreen)" in err
    assert loopback_shell.posted == []


def test_refresh_reaches_one_window_or_every_page_of_an_app(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_layout_cli(["refresh", "self"], layout_context) == 0
    loopback_shell.refresh_target = None
    assert run_layout_cli(["refresh", "--app", "files"], layout_context) == 0
    assert loopback_shell.posted_ops() == [("refresh", {"window": "self"}), ("refresh", {"app": "files"})]
    err = capsys.readouterr().err
    assert "(sent refresh to client c1)" in err and "(sent refresh to every client)" in err
    with pytest.raises(SystemExit):
        run_layout_cli(["refresh"], layout_context)
    with pytest.raises(SystemExit):
        run_layout_cli(["refresh", "self", "--app", "files"], layout_context)
    # A whole-app refresh reaches every client, so a --client or --desktop beside it is refused rather
    # than silently dropped.
    with pytest.raises(SystemExit):
        run_layout_cli(["refresh", "--app", "files", "--client", "c2"], layout_context)
    assert "do not apply" in capsys.readouterr().err


# the read commands


def test_context_and_load_ride_the_op_route(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = ClientActivitySummary(
        client_id=ClientId("c1"),
        active_desktop=DesktopId("home"),
        last_seen="2026-09-04T00:00:00Z",
        is_connected=True,
        recent_messages=(),
    )
    loopback_shell.context_clients = [summary]
    assert run_layout_cli(["context"], layout_context) == 0
    assert json.loads(capsys.readouterr().out) == [summary.model_dump(mode="json")]
    loopback_shell.op_answer = desktop_answer(fake_desktop("research"), "c1", None)
    assert run_layout_cli(["load", "Research", "--client", "c1"], layout_context) == 0
    assert "switched client c1 onto desktop research" in capsys.readouterr().err
    assert loopback_shell.posted_ops() == [("context", {}), ("load", {"desktop": "Research", "client": "c1"})]


def test_desktops_and_list_read_the_inventory_document(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    new_viewer = RegistryLaunchPath(
        id=LaunchPathId("new"), label=NonEmptyStr("New File Viewer"), path=LaunchPathValue("/")
    )
    files = fake_app(
        "files",
        launch_paths=[new_viewer],
        default_shortcuts=[DefaultShortcut(launch=LaunchPathId("new"), mode=ShortcutMode.FOCUS)],
    )
    shortcut = ShortcutView.model_validate(
        {
            "target": {"kind": "launch", "app": "files", "launch": "new"},
            "mode": "focus",
            "cell": {"column": 0, "row": 0},
            "app_display_name": "Files",
            "launch_label": "New File Viewer",
        }
    )
    home = fake_desktop("home", [_FILES_WINDOW])
    popped_out = PoppedOutWindow(window_id=WindowId(_FILES_ID), desktop_id=DesktopId("home"), is_ghost_hidden=False)
    clients = (
        InventoryClient(
            id=ClientId("c1"),
            active_desktop=DesktopId("home"),
            last_seen=FAKE_TIME,
            shown_history=("home", _FILES_ID),
            is_connected=True,
            shown=(WindowId(_FILES_ID),),
            popped_out=(popped_out,),
        ),
        InventoryClient(id=ClientId("c2"), last_seen=FAKE_TIME, is_connected=False, shown=()),
    )
    inventory = InventoryDocument(
        is_preview=False,
        workspace_name="workspace",
        desktops=(home,),
        apps=(files, fake_app("terminal-pty", is_internal=True)),
        clients=clients,
        shortcuts={OWNER_PARTICIPANT_KEY: (shortcut,)},
    )
    loopback_shell.get_answers[INVENTORY_ROUTE] = (200, inventory.model_dump(mode="json"))
    assert run_layout_cli(["desktops", "--json"], layout_context) == 0
    desktops = json.loads(capsys.readouterr().out)
    assert desktops["desktops"] == [
        {
            "id": "home",
            "name": "Home",
            "wallpaper": None,
            "windows": [
                {
                    "id": _FILES_ID,
                    "app": "files",
                    "path": "/notes/",
                    "title": "notes",
                    "is_pinned": False,
                    "scope": "linked",
                    "client_paths": {},
                }
            ],
        }
    ]
    assert [
        (client["id"], client["active_desktop"], client["shown"], client["popped_out"], client["shown_history"])
        for client in desktops["clients"]
    ] == [
        ("c1", "home", [_FILES_ID], [popped_out.model_dump(mode="json")], ["home", _FILES_ID]),
        ("c2", None, [], [], []),
    ]
    assert run_layout_cli(["list", "--json"], layout_context) == 0
    listing = json.loads(capsys.readouterr().out)
    # Internal apps are the shell's own; they are not listed.
    assert [app["name"] for app in listing["apps"]] == ["files"]
    assert listing["apps"][0]["launch_paths"] == [new_viewer.model_dump(mode="json")]
    assert listing["apps"][0]["windows"] == [
        {
            "id": _FILES_ID,
            "app": "files",
            "path": "/notes/",
            "title": "notes",
            "is_pinned": False,
            "scope": "linked",
            "client_paths": {},
            "desktop": "home",
        }
    ]
    assert [desktop["id"] for desktop in listing["desktops"]] == ["home"]


def test_list_gives_each_app_the_link_to_write_for_it(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app's address on the domain the workspace was last shared under is its link, so any client the workspace
    is shared with can open it; with none, its port-less ``<label>.localhost`` address is (``<name>.localhost`` for a
    row with no label), which no change of the app's port leaves stale."""
    shared = fake_app("files").model_copy(update={"share_url": "https://files-ab12cd34.0123.us1.example.com/"})
    unshared = fake_app("notes").model_copy(update={"label": "notes-zz11yy22", "url": AppUrl("http://localhost:8095")})
    unlabelled = fake_app("legacy").model_copy(update={"url": AppUrl("http://localhost:8096")})
    inventory = InventoryDocument(
        is_preview=False, workspace_name="workspace", desktops=(), apps=(shared, unshared, unlabelled), clients=()
    )
    loopback_shell.get_answers[INVENTORY_ROUTE] = (200, inventory.model_dump(mode="json"))

    assert run_layout_cli(["list", "--json"], layout_context) == 0

    listing = json.loads(capsys.readouterr().out)
    assert [(app["name"], app["link"]) for app in listing["apps"]] == [
        ("files", "https://files-ab12cd34.0123.us1.example.com/"),
        ("notes", "http://notes-zz11yy22.localhost/"),
        ("legacy", "http://legacy.localhost/"),
    ]


def test_desktops_lists_no_popped_out_windows_for_a_shell_older_than_the_popped_out_rules(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    client = InventoryClient(id=ClientId("c1"), last_seen=FAKE_TIME, is_connected=True, shown=())
    inventory = InventoryDocument(
        is_preview=False, workspace_name="workspace", desktops=(fake_desktop("home"),), apps=(), clients=(client,)
    ).model_dump(mode="json")
    for listed_client in inventory["clients"]:
        del listed_client["popped_out"]
    loopback_shell.get_answers[INVENTORY_ROUTE] = (200, inventory)

    assert run_layout_cli(["desktops"], layout_context) == EXIT_OK

    assert [client["popped_out"] for client in json.loads(capsys.readouterr().out)["clients"]] == [[]]


def test_list_reads_the_one_default_shortcut_of_a_shell_older_than_the_shortcut_list(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = InventoryDocument(
        is_preview=False,
        workspace_name="workspace",
        desktops=(),
        apps=(fake_app("files"), fake_app("notes")),
        clients=(),
    ).model_dump(mode="json")
    files, notes = inventory["apps"]
    del files["default_shortcuts"], notes["default_shortcuts"]
    files["default_shortcut"] = {"launch": "new", "mode": "focus"}
    notes["default_shortcut"] = None
    loopback_shell.get_answers[INVENTORY_ROUTE] = (200, inventory)

    assert run_layout_cli(["list", "--json"], layout_context) == EXIT_OK

    listing = json.loads(capsys.readouterr().out)
    assert [(app["name"], app["default_shortcuts"]) for app in listing["apps"]] == [
        ("files", [{"launch": "new", "mode": "focus"}]),
        ("notes", []),
    ]
    assert all("default_shortcut" not in app for app in listing["apps"])


# shortcuts and the wallpaper


def test_shortcut_verbs_post_for_the_person_behind_the_client_and_print_their_shortcuts(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    row = {
        "target": {"kind": "launch", "app": "docs", "launch": "open"},
        "mode": "new",
        "cell": {"column": 1, "row": 0},
        "app_display_name": "Docs",
        "launch_label": "Docs",
    }
    loopback_shell.op_answer = ShortcutsOpAnswer(
        client_id=ClientId("c2"),
        person=ParticipantKey("user:u-2"),
        shortcuts=(ShortcutView.model_validate(row),),
    ).model_dump(mode="json")
    assert run_layout_cli(["shortcuts", "--client", "c2", "--json"], layout_context) == 0
    assert json.loads(capsys.readouterr().out) == {"person": "user:u-2", "shortcuts": [row]}
    assert (
        run_layout_cli(
            ["shortcut", "set", "docs", "open", "--mode", "new", "--cell", "1,0", "--client", "c2"], layout_context
        )
        == 0
    )
    assert run_layout_cli(["shortcut", "move", "docs", "open", "--cell", "2,0"], layout_context) == 0
    assert run_layout_cli(["shortcut", "remove", "docs", "open"], layout_context) == 0
    assert loopback_shell.posted_ops() == [
        ("shortcuts", {"client": "c2"}),
        (
            "shortcut_set",
            {"app": "docs", "launch": "open", "mode": "new", "cell": {"column": 1, "row": 0}, "client": "c2"},
        ),
        ("shortcut_move", {"app": "docs", "launch": "open", "cell": {"column": 2, "row": 0}}),
        ("shortcut_remove", {"app": "docs", "launch": "open"}),
    ]
    captured = capsys.readouterr()
    assert "set shortcut docs open (new) for user:u-2 (client c2)" in captured.err
    assert "moved shortcut docs open to cell 2,0" in captured.err
    assert "removed shortcut docs open" in captured.err
    assert _json_documents(captured.out) == [{"person": "user:u-2", "shortcuts": [row]}] * 3


@pytest.mark.parametrize(
    "argv",
    [
        ["shortcuts", "--desktop", "Research"],
        ["shortcut", "set", "docs", "open", "--desktop", "Research"],
        ["shortcut", "move", "docs", "open", "--cell", "1,0", "--desktop", "Research"],
        ["shortcut", "remove", "docs", "open", "--desktop", "Research"],
    ],
    ids=lambda argv: " ".join(argv),
)
def test_shortcut_verbs_take_no_desktop(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, argv: list[str]
) -> None:
    """Shortcuts are a person's, so naming a desktop is a usage error and nothing is posted."""
    with pytest.raises(SystemExit):
        run_layout_cli(argv, layout_context)
    assert loopback_shell.posted_ops() == []


def test_wallpaper_verb_posts_to_the_desktop(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = desktop_answer(fake_desktop("research"), "c1", None)
    assert run_layout_cli(["wallpaper", "bundled", "dunes", "--desktop", "Research"], layout_context) == 0
    assert run_layout_cli(["wallpaper", "none"], layout_context) == 0
    assert loopback_shell.posted_ops() == [
        ("wallpaper", {"wallpaper": {"kind": "bundled", "name": "dunes"}, "desktop": "Research"}),
        ("wallpaper", {"wallpaper": None}),
    ]
    captured = capsys.readouterr()
    assert "set the wallpaper to bundled dunes on desktop research" in captured.err
    assert "cleared the wallpaper" in captured.err
    with pytest.raises(SystemExit):
        run_layout_cli(["wallpaper", "sky"], layout_context)
    with pytest.raises(SystemExit):
        run_layout_cli(["wallpaper", "none", "dunes"], layout_context)


# exit codes and the wire


@pytest.mark.parametrize(
    ("response", "exit_code", "fragment"),
    [
        ((409, {"detail": "a save is in flight"}), EXIT_CONFLICT, "'focus' rejected (HTTP 409)"),
        ((503, {"detail": "the app is still starting"}), EXIT_CONFLICT, "'focus' rejected (HTTP 503)"),
        ((404, {"detail": "No window win-x"}), EXIT_ERROR, "'focus' target not found"),
        ((400, {"detail": "bad"}), EXIT_ERROR, "'focus' rejected (HTTP 400)"),
        ((412, {"detail": "no client"}), EXIT_ERROR, "'focus' has no client"),
        # A proxy's error page rather than the shell's JSON: reported as it came.
        ((500, "<html>boom</html>"), EXIT_ERROR, "'focus' failed (HTTP 500): <html>boom</html>"),
    ],
)
def test_refusals_map_to_exit_codes(
    loopback_shell: LoopbackShell,
    layout_context: LayoutCliContext,
    capsys: pytest.CaptureFixture[str],
    response: tuple[int, dict[str, Any] | str],
    exit_code: int,
    fragment: str,
) -> None:
    loopback_shell.op_refusal = response
    assert run_layout_cli(["focus", "self"], layout_context) == exit_code
    assert fragment in capsys.readouterr().err


def test_a_refusal_is_printed_whole_so_the_412_names_the_clients_it_lists(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    detail = (
        "Could not tell which client this op is for: no client has messaged the requesting agent and "
        "2 client(s) are connected. Pass --client <id> (see `workspace-layout context`). "
        "Connected clients: 9b2f0e8c-4a51-4c1e-9d0f-2f6a7c3b1e44 (desktop=home), "
        "5d7a1c3e-8f20-4b6d-a1e9-0c4b2d8f6a13 (desktop=research)."
    )
    loopback_shell.op_refusal = (412, {"detail": detail})

    assert run_layout_cli(["focus", "self"], layout_context) == EXIT_ERROR
    assert detail in capsys.readouterr().err


def test_an_unreachable_shell_is_an_error(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.close()
    assert run_layout_cli(["focus", "self"], layout_context) == EXIT_ERROR
    assert "could not reach" in capsys.readouterr().err
    assert run_layout_cli(["desktops"], layout_context) == EXIT_ERROR
    assert "could not read the inventory" in capsys.readouterr().err


def test_every_op_carries_the_requester_in_its_body(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext
) -> None:
    """The requester rides in the body as ``{app, marker}``, posted as JSON to the op route; no header names the
    agent (the shell reads none)."""
    asking = layout_context._replace(requester_chat_id="agent-42")

    assert run_layout_cli(["focus", "self"], asking) == EXIT_OK

    assert loopback_shell.posted == [
        (
            LAYOUT_OP_ROUTE,
            {"op": "focus", "args": {"window": "self"}, "requester": {"app": "chat", "marker": "agent-42"}},
        )
    ]
    assert loopback_shell.posted_content_types == ["application/json"]


def test_a_read_timeout_is_an_unreachable_shell(
    layout_context: LayoutCliContext, silent_shell_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    wedged = LayoutCliContext(
        shell_url=silent_shell_url,
        apps_file=layout_context.apps_file,
        requester_chat_id=None,
        registration_timeout_seconds=0.0,
        read_timeout_seconds=0.2,
        op_timeout_seconds=0.2,
    )

    assert run_layout_cli(["focus", "self"], wedged) == EXIT_ERROR
    assert "could not reach the workspace shell" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["context"],
        ["load", "Research"],
        ["open", "files", "--path", "/notes/", "--if-present", "new", "--desktop", "Research", "--client", "c1"],
        ["open", "files", "--path", "/notes/", "--if-present", "focus"],
        ["open", "terminal", "--launch", "new", "--param", "workdir=/data", "--minimized"],
        ["open", "https://example.com"],
        ["open", "files", "--beside", "self"],
        ["show", "files", "--path", "/a?view", "--showing", "/a", "--repoint", "/"],
        ["focus", "self"],
        ["minimize", "pinned"],
        ["restore", "files"],
        ["maximize", "win-0000000000000001"],
        ["close", "self"],
        ["place", "self", "--state", "snapped-left"],
        ["place", "self", "--state", "snapped-right"],
        ["place", "self", "--state", "maximized"],
        ["place", "self", "--state", "fullscreen"],
        ["place", "self", "--frame", "0.1,0.1,0.5,0.5"],
        ["navigate", "self", "/b"],
        ["refresh", "self", "--client", "c1"],
        ["refresh", "--app", "files"],
        ["shortcuts"],
        ["shortcut", "set", "files", "new", "--mode", "new", "--cell", "0,1"],
        ["shortcut", "set", "files", "new", "--mode", "focus"],
        ["shortcut", "move", "files", "new", "--cell", "1,1"],
        ["shortcut", "remove", "files", "new"],
        ["wallpaper", "file", "beach"],
        ["wallpaper", "none"],
    ],
    ids=lambda argv: " ".join(argv),
)
def test_every_subcommand_posts_a_body_the_shells_own_request_models_take(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, argv: list[str]
) -> None:
    """The command spells each body by hand and the shell reads it with the request models, so every subcommand, and
    every word a flag chooses, is checked against those models here."""
    # One answer with what every verb reads from its own: a desktop op's, a show's, and a shortcut op's.
    loopback_shell.op_answer = {
        **_answer([_FILES_WINDOW], _FILES_ID),
        "shown": "raised",
        "person": OWNER_PARTICIPANT_KEY,
        "shortcuts": [],
    }

    assert run_layout_cli(argv, layout_context) == EXIT_OK

    assert len(loopback_shell.posted) == 1
    assert describe_op_body_problem(loopback_shell.posted[0][1]) is None


def test_an_answer_that_is_not_the_contracts_is_an_error_naming_what_it_lacks(
    loopback_shell: LoopbackShell, layout_context: LayoutCliContext, capsys: pytest.CaptureFixture[str]
) -> None:
    loopback_shell.op_answer = {"ok": True, "window_id": _CHAT_ID}
    assert run_layout_cli(["focus", "self"], layout_context) == EXIT_ERROR
    assert "The shell answered the focus without 'desktop'" in capsys.readouterr().err
    loopback_shell.get_answers[INVENTORY_ROUTE] = (200, {"clients": []})
    assert run_layout_cli(["desktops"], layout_context) == EXIT_ERROR
    assert "could not read the inventory: it has no 'desktops'" in capsys.readouterr().err


def test_the_command_loads_no_pydantic() -> None:
    """An agent pays the command's import time on every layout call; pydantic and the typed client are most of what
    the library would otherwise load."""
    probe = (
        "import sys, workspace_layout.cli; "
        "print(sorted({m.split('.')[0] for m in sys.modules} & {'pydantic', 'pydantic_core', 'loguru', 'asyncio'}))"
    )
    loaded = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
    assert loaded.strip() == "[]"
