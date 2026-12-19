"""Acceptance test for the agent-driven desktop pipeline.

Exercises the full backend path the agent-facing helper depends on:
the ``workspace-layout`` command (subprocess) -> ``POST /api/layout/broadcast``
(loopback Flask route) -> the desktop and placement files -> the broadcaster's
``desktops_updated`` and ``placements_updated`` messages. The WS-to-DOM step is
``test_e2e.py``'s.

The machine the command sees is a registry with two rows, both stand-in apps
served over loopback so the liveness probe finds them running. Broadcaster
output is observed via the broadcaster's own queue-registration API rather than
a live WebSocket.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.testing import drain_messages
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.testing import PIPELINE_CLIENT_ID
from imbue.system_interface.testing import PIPELINE_DEFAULT_DESKTOP_ID
from imbue.system_interface.testing import PIPELINE_SEEDED_APP_NAME
from imbue.system_interface.testing import PIPELINE_STUB_APP_NAME
from imbue.system_interface.testing import PipelineHarness

pytestmark = pytest.mark.acceptance

# A chat title, for the retired ``chat:<title>`` spelling the command must refuse.
_SEEDED_TITLE = "alice"
# The requesting agent, which the command resolves ``self`` and its attribution against.
_AGENT_ID = "agent-test-alice"

# The console script the workspace-layout library installs beside this interpreter.
_LAYOUT_COMMAND = Path(sys.executable).parent / "workspace-layout"


def _run_layout_command(args: list[str], harness: PipelineHarness, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Invoke the ``workspace-layout`` command as a subprocess against the test server.

    ``cwd`` is a sandbox so nothing relative resolves into the repo; the registry the
    command reads is the fixture's, through ``MINDS_APPS_FILE``.
    """
    return subprocess.run(
        [str(_LAYOUT_COMMAND), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env={
            "PATH": sys.exec_prefix + "/bin:/usr/bin:/bin",
            "PYTHONPATH": "",
            "MINDS_WORKSPACE_SERVER_URL": harness.base_url,
            "MINDS_APPS_FILE": str(harness.registry_path),
            "MNGR_AGENT_ID": _AGENT_ID,
        },
        timeout=15,
    )


def _listing(harness: PipelineHarness, cwd: Path) -> dict[str, dict[str, Any]]:
    """``workspace-layout list --json`` as ``{app name: entry}``."""
    result = _run_layout_command(["list", "--json"], harness, cwd)
    assert result.returncode == 0, f"stderr={result.stderr!r}"
    return {entry["name"]: entry for entry in json.loads(result.stdout)["apps"]}


def _windows(harness: PipelineHarness, cwd: Path) -> list[dict[str, Any]]:
    """Every window on every desktop, as ``workspace-layout desktops --json`` lists them."""
    result = _run_layout_command(["desktops", "--json"], harness, cwd)
    assert result.returncode == 0, f"stderr={result.stderr!r}"
    return [window for desktop in json.loads(result.stdout)["desktops"] for window in desktop["windows"]]


def _sandbox(tmp_path: Path) -> Path:
    sandbox = tmp_path / "cwd"
    sandbox.mkdir(exist_ok=True)
    return sandbox


@pytest.mark.flaky
def test_context_and_desktops_round_trip_through_the_command_and_endpoint(
    layout_server: PipelineHarness, tmp_path: Path
) -> None:
    """``context --json`` is empty for a machine nobody has opened and lists a client as soon as it connects,
    before it has messaged; ``desktops --json`` lists the default desktop with no windows."""
    sandbox = _sandbox(tmp_path)

    context = _run_layout_command(["context", "--json"], layout_server, sandbox)
    assert context.returncode == 0, f"stderr={context.stderr!r}"
    assert json.loads(context.stdout) == []

    client_queue = layout_server.broadcaster.register()
    layout_server.broadcaster.set_client_info(client_queue, "client-silent", "home")
    try:
        connected = _run_layout_command(["context", "--json"], layout_server, sandbox)
        assert connected.returncode == 0, f"stderr={connected.stderr!r}"
        (entry,) = json.loads(connected.stdout)
        assert entry["client_id"] == "client-silent"
        assert entry["is_connected"] is True and entry["active_desktop"] == "home"
    finally:
        layout_server.broadcaster.unregister(client_queue)

    desktops = _run_layout_command(["desktops", "--json"], layout_server, sandbox)
    assert desktops.returncode == 0, f"stderr={desktops.stderr!r}"
    listed = json.loads(desktops.stdout)
    assert [(desktop["id"], desktop["windows"]) for desktop in listed["desktops"]] == [
        (PIPELINE_DEFAULT_DESKTOP_ID, [])
    ]


def test_an_op_with_no_client_to_target_fails_with_412_but_an_open_lands_unplaced(
    layout_server: PipelineHarness, tmp_path: Path
) -> None:
    """With no client connected or recorded, there is nobody's placements to edit, and the command says so; an
    open still lands, unplaced, since a window is shared."""
    opened = _run_layout_command(["open", PIPELINE_STUB_APP_NAME, "--minimized"], layout_server, _sandbox(tmp_path))
    window_id = opened.stdout.strip()
    result = _run_layout_command(["minimize", window_id], layout_server, _sandbox(tmp_path))

    assert opened.returncode == 0, opened.stderr
    assert window_id.startswith("win-") and "for no client" in opened.stderr
    assert result.returncode == 1
    assert "Could not tell which client" in result.stderr and "--client" in result.stderr


def test_list_shows_every_app_with_its_launch_paths(layout_server: PipelineHarness, tmp_path: Path) -> None:
    """``list --json`` is the inventory: every app a user can open, its launch paths, and whether it runs."""
    listing = _listing(layout_server, _sandbox(tmp_path))

    assert set(listing) == {PIPELINE_SEEDED_APP_NAME, PIPELINE_STUB_APP_NAME}
    # An app declaring no launch path offers the synthesized ``open`` at its root.
    assert [(launch["id"], launch["path"]) for launch in listing[PIPELINE_STUB_APP_NAME]["launch_paths"]] == [
        ("open", "/")
    ]
    assert [launch["id"] for launch in listing[PIPELINE_SEEDED_APP_NAME]["launch_paths"]] == ["new", "subagent"]
    assert listing[PIPELINE_STUB_APP_NAME]["is_running"] is True
    assert listing[PIPELINE_STUB_APP_NAME]["windows"] == []


# Starts the command once per verb, and every start pays for the interpreter and its imports.
@pytest.mark.timeout(30)
def test_open_lands_a_window_the_window_verbs_arrange_and_close_takes_away(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``open docs`` opens a window at the app's launch path on the connected client's desktop and prints its
    id; ``focus``, ``place``, and ``minimize`` edit that client's placements; ``close`` removes the window for
    everyone; the writes are announced to the client."""
    sandbox = _sandbox(tmp_path)

    opened = _run_layout_command(["open", PIPELINE_STUB_APP_NAME], layout_server, sandbox)
    assert opened.returncode == 0, f"stderr={opened.stderr!r}"
    window_id = opened.stdout.strip()
    assert window_id.startswith("win-")
    assert f"opened window {window_id} ({PIPELINE_STUB_APP_NAME} at /)" in opened.stderr
    (window,) = _windows(layout_server, sandbox)
    assert (window["id"], window["app"], window["path"]) == (window_id, PIPELINE_STUB_APP_NAME, "/")
    assert [entry["id"] for entry in _listing(layout_server, sandbox)[PIPELINE_STUB_APP_NAME]["windows"]] == [
        window_id
    ]

    # Opening the app again focuses the window already at its launch path rather than opening another.
    focused = _run_layout_command(["open", PIPELINE_STUB_APP_NAME], layout_server, sandbox)
    assert focused.returncode == 0, f"stderr={focused.stderr!r}"
    assert focused.stdout.strip() == window_id
    assert len(_windows(layout_server, sandbox)) == 1

    def placement_states() -> list[tuple[str, str, bool]]:
        stored = _get_json(layout_server, f"/api/placements/{PIPELINE_DEFAULT_DESKTOP_ID}?client={PIPELINE_CLIENT_ID}")
        return [(row["window_id"], row["state"], row["is_minimized"]) for row in stored["placements"]]

    for verb, extra, expected in (
        ("focus", [], (window_id, "NORMAL", False)),
        ("place", ["--state", "snapped-left"], (window_id, "SNAPPED_LEFT", False)),
        ("minimize", [], (window_id, "SNAPPED_LEFT", True)),
        ("restore", [], (window_id, "NORMAL", False)),
        ("maximize", [], (window_id, "MAXIMIZED", False)),
        ("place", ["--state", "fullscreen"], (window_id, "FULLSCREEN", False)),
        ("place", ["--frame", "0.1,0.1,0.5,0.5"], (window_id, "NORMAL", False)),
    ):
        result = _run_layout_command([verb, window_id, *extra], layout_server, sandbox)
        assert result.returncode == 0, f"{verb}: stderr={result.stderr!r}"
        assert placement_states() == [expected], verb

    closed = _run_layout_command(["close", window_id], layout_server, sandbox)
    assert closed.returncode == 0, f"stderr={closed.stderr!r}"
    assert _windows(layout_server, sandbox) == []
    types = [message["type"] for message in drain_messages(connected_client)]
    assert "desktops_updated" in types and "placements_updated" in types
    # Focusing what is gone is a 404 with the window named.
    missing = _run_layout_command(["focus", window_id], layout_server, sandbox)
    assert missing.returncode == 1 and window_id in missing.stderr


# Starts the command once per show and read, and every start pays for the interpreter and its imports.
@pytest.mark.timeout(30)
def test_show_raises_a_window_already_showing_the_page_and_moves_only_what_repoint_names(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``show`` opens a window only when none shows the page: a second ``show`` of the page, or of another page
    that names it with ``--showing``, raises the same window; ``--repoint`` lets it move that window once the person
    has clicked in it (until then it holds what the shows put up for them), and without it another page gets a window
    of its own."""
    sandbox = _sandbox(tmp_path)

    def show(*argv: str) -> subprocess.CompletedProcess[str]:
        result = _run_layout_command(["show", PIPELINE_STUB_APP_NAME, *argv], layout_server, sandbox)
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        return result

    first = show("--path", "/a")
    window_id = first.stdout.strip()
    assert first.stderr.startswith(f"opened window {window_id} ({PIPELINE_STUB_APP_NAME} at /a)")

    assert show("--path", "/a").stdout.strip() == window_id
    showing = show("--path", "/b", "--showing", "/a")
    assert showing.stdout.strip() == window_id and showing.stderr.startswith("raised window")
    assert [window["path"] for window in _windows(layout_server, sandbox)] == ["/a"]

    _click_in(layout_server, window_id)
    repointed = show("--path", "/b", "--repoint", "/a")
    assert repointed.stdout.strip() == window_id and repointed.stderr.startswith("navigated window")
    assert [window["path"] for window in _windows(layout_server, sandbox)] == ["/b"]

    elsewhere = show("--path", "/c")
    assert elsewhere.stdout.strip() != window_id
    assert [window["path"] for window in _windows(layout_server, sandbox)] == ["/b", "/c"]


def test_open_at_a_path_names_the_page_and_self_names_the_callers_window(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``open chat --path /?chat=<id>`` opens the page itself (no launch path); ``self`` resolves
    to the window of the requester's chat; ``navigate`` points a window elsewhere; a second window of the app
    is reached by the app's name."""
    sandbox = _sandbox(tmp_path)
    own_path = f"/?chat={_AGENT_ID}"

    opened = _run_layout_command(["open", PIPELINE_SEEDED_APP_NAME, "--path", own_path], layout_server, sandbox)
    assert opened.returncode == 0, f"stderr={opened.stderr!r}"
    own_window_id = opened.stdout.strip()
    (window,) = _windows(layout_server, sandbox)
    assert window["path"] == own_path

    focused = _run_layout_command(["focus", "self"], layout_server, sandbox)
    assert focused.returncode == 0, f"stderr={focused.stderr!r}"
    assert f"focused window {own_window_id}" in focused.stderr

    navigated = _run_layout_command(["navigate", "self", "/?chat=other"], layout_server, sandbox)
    assert navigated.returncode == 0, f"stderr={navigated.stderr!r}"
    assert [window["path"] for window in _windows(layout_server, sandbox)] == ["/?chat=other"]
    # With its marker gone from every path, ``self`` names nothing.
    gone = _run_layout_command(["focus", "self"], layout_server, sandbox)
    assert gone.returncode == 1 and "self" in gone.stderr

    by_app = _run_layout_command(["maximize", PIPELINE_SEEDED_APP_NAME], layout_server, sandbox)
    assert by_app.returncode == 0, f"stderr={by_app.stderr!r}"
    assert f"maximized window {own_window_id}" in by_app.stderr


@pytest.mark.parametrize(
    ("argv", "expected_hint"),
    [
        (["open", f"app:{PIPELINE_STUB_APP_NAME}"], "give an app name and a path"),
        (["open", f"chat:{_SEEDED_TITLE}"], "give an app name and a path"),
        (["focus", f"app:{PIPELINE_STUB_APP_NAME}?instance=x"], "give an app name and a path"),
        (["split", PIPELINE_STUB_APP_NAME, "--relative-to", "self"], "not a desktop verb"),
        (["rename", f"app:{PIPELINE_STUB_APP_NAME}?instance=x", "Docs"], "not a desktop verb"),
    ],
)
def test_retired_spellings_and_verbs_are_refused_before_they_reach_the_shell(
    layout_server: PipelineHarness,
    connected_client: "queue.Queue[str | None]",
    tmp_path: Path,
    argv: list[str],
    expected_hint: str,
) -> None:
    """A retired form fails at the command, naming what to use instead, and opens nothing."""
    result = _run_layout_command(argv, layout_server, _sandbox(tmp_path))

    assert result.returncode != 0
    assert expected_hint in result.stderr
    assert _windows(layout_server, _sandbox(tmp_path)) == []


def test_a_url_needs_the_screen_app(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``open https://...`` is the Screen's ``browser`` launch path, so with no Screen registered it fails naming it."""
    result = _run_layout_command(["open", "https://example.com/"], layout_server, _sandbox(tmp_path))

    assert result.returncode != 0 and "screen" in result.stderr
    assert _windows(layout_server, _sandbox(tmp_path)) == []


def test_unknown_app_is_refused_by_name(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``open nowhere`` names the missing registration and opens nothing."""
    result = _run_layout_command(["open", "nowhere"], layout_server, _sandbox(tmp_path))

    assert result.returncode != 0
    assert "nowhere" in result.stderr
    assert _windows(layout_server, _sandbox(tmp_path)) == []


def _shortcut_pairs(shortcuts: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(row["target"]["app"], row["target"]["launch"]) for row in shortcuts]


def test_shortcuts_are_set_moved_and_removed_for_the_person_behind_the_target_client(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``shortcut set`` puts an app's launch path on the backdrop of the person behind the target client,
    ``shortcut move`` puts it in another cell, and ``shortcut remove`` takes it off; each prints the person's
    shortcuts as they stand, and none names or switches a desktop."""
    sandbox = _sandbox(tmp_path)

    set_result = _run_layout_command(
        ["shortcut", "set", PIPELINE_STUB_APP_NAME, "open", "--mode", "new", "--cell", "1,0"], layout_server, sandbox
    )
    assert set_result.returncode == 0, f"stderr={set_result.stderr!r}"
    listed = _run_layout_command(["shortcuts", "--json"], layout_server, sandbox)
    assert listed.returncode == 0, f"stderr={listed.stderr!r}"
    shortcuts = json.loads(listed.stdout)
    # The one connected client names no user, so it is the workspace owner's.
    assert set(shortcuts) == {"person", "shortcuts"} and shortcuts["person"] == "owner"
    assert _shortcut_pairs(shortcuts["shortcuts"]) == [
        (PIPELINE_SEEDED_APP_NAME, "new"),
        (PIPELINE_STUB_APP_NAME, "open"),
    ]
    rows = {(row["target"]["app"], row["target"]["launch"]): row for row in shortcuts["shortcuts"]}
    assert rows[(PIPELINE_STUB_APP_NAME, "open")]["mode"] == "new"
    assert rows[(PIPELINE_STUB_APP_NAME, "open")]["cell"] == {"column": 1, "row": 0}

    moved = _run_layout_command(
        ["shortcut", "move", PIPELINE_STUB_APP_NAME, "open", "--cell", "2,1"], layout_server, sandbox
    )
    assert moved.returncode == 0, f"stderr={moved.stderr!r}"
    own = _get_json(layout_server, "/api/shortcuts/me")
    assert own["person"] == "owner"
    (shortcut,) = [shortcut for shortcut in own["shortcuts"] if shortcut["target"]["app"] == PIPELINE_STUB_APP_NAME]
    assert shortcut["cell"] == {"column": 2, "row": 1}
    # The ``desktops`` listing carries every person's shortcuts beside the desktops, and none under a desktop.
    desktops = _run_layout_command(["desktops", "--json"], layout_server, sandbox)
    assert desktops.returncode == 0, f"stderr={desktops.stderr!r}"
    assert all("shortcuts" not in desktop for desktop in json.loads(desktops.stdout)["desktops"])
    assert _get_json(layout_server, "/api/inventory")["shortcuts"] == {"owner": own["shortcuts"]}

    removed = _run_layout_command(["shortcut", "remove", PIPELINE_STUB_APP_NAME, "open"], layout_server, sandbox)
    assert removed.returncode == 0, f"stderr={removed.stderr!r}"
    listed_after = _run_layout_command(["shortcuts", "--json"], layout_server, sandbox)
    assert _shortcut_pairs(json.loads(listed_after.stdout)["shortcuts"]) == [(PIPELINE_SEEDED_APP_NAME, "new")]


@pytest.mark.parametrize(
    "arguments",
    [
        ["shortcuts", "--json"],
        ["shortcut", "set", PIPELINE_STUB_APP_NAME, "open"],
        ["shortcut", "move", PIPELINE_SEEDED_APP_NAME, "new", "--cell", "2,1"],
        ["shortcut", "remove", PIPELINE_SEEDED_APP_NAME, "new"],
    ],
)
def test_the_shortcut_commands_no_longer_take_a_desktop(
    layout_server: PipelineHarness,
    connected_client: "queue.Queue[str | None]",
    tmp_path: Path,
    arguments: list[str],
) -> None:
    before = _get_json(layout_server, "/api/shortcuts/me")

    refused = _run_layout_command(
        [*arguments, "--desktop", PIPELINE_DEFAULT_DESKTOP_ID], layout_server, _sandbox(tmp_path)
    )

    assert refused.returncode != 0 and "--desktop" in refused.stderr
    assert _get_json(layout_server, "/api/shortcuts/me") == before


def test_a_shortcut_command_aimed_at_a_visitors_client_edits_that_visitors_shortcuts(
    layout_server: PipelineHarness, connected_client: "queue.Queue[str | None]", tmp_path: Path
) -> None:
    """``--client`` picks the person whose shortcuts the command edits, connected or not, and leaves that client on
    the desktop it was on."""
    sandbox = _sandbox(tmp_path)
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    arrival = _post_json(layout_server, "/api/browsers/alice-laptop/arrive", identity_headers(alice))
    alices_client_id = arrival["client_id"]
    assert arrival["desktop_id"] == "alice"

    removed = _run_layout_command(
        ["shortcut", "remove", PIPELINE_SEEDED_APP_NAME, "new", "--client", alices_client_id], layout_server, sandbox
    )
    added = _run_layout_command(
        ["shortcut", "set", PIPELINE_STUB_APP_NAME, "open", "--client", alices_client_id], layout_server, sandbox
    )
    listed = _run_layout_command(["shortcuts", "--json", "--client", alices_client_id], layout_server, sandbox)

    assert removed.returncode == 0, f"stderr={removed.stderr!r}"
    assert added.returncode == 0, f"stderr={added.stderr!r}"
    assert listed.returncode == 0, f"stderr={listed.stderr!r}"
    alices = json.loads(listed.stdout)
    assert alices["person"] == "user:user-alice"
    assert _shortcut_pairs(alices["shortcuts"]) == [(PIPELINE_STUB_APP_NAME, "open")]
    # The owner's list is as it was seeded, and the listing carries both.
    owners = _get_json(layout_server, "/api/shortcuts/me")
    assert owners["person"] == "owner" and _shortcut_pairs(owners["shortcuts"]) == [(PIPELINE_SEEDED_APP_NAME, "new")]
    inventory = _get_json(layout_server, "/api/inventory")
    assert inventory["shortcuts"] == {"owner": owners["shortcuts"], "user:user-alice": alices["shortcuts"]}
    by_id = {client["id"]: client for client in inventory["clients"]}
    assert by_id[alices_client_id]["active_desktop"] == "alice"


def test_the_command_runs_without_a_registry_file_for_read_ops(layout_server: PipelineHarness, tmp_path: Path) -> None:
    """``desktops --json`` needs no registry on disk: the shell answers it."""
    sandbox = _sandbox(tmp_path)
    result = subprocess.run(
        [str(_LAYOUT_COMMAND), "desktops", "--json"],
        capture_output=True,
        text=True,
        cwd=str(sandbox),
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": "",
            "MINDS_WORKSPACE_SERVER_URL": layout_server.base_url,
            "MINDS_APPS_FILE": str(tmp_path / "absent.toml"),
        },
        timeout=15,
    )
    assert result.returncode == 0, f"stderr={result.stderr!r}"
    assert [desktop["id"] for desktop in json.loads(result.stdout)["desktops"]] == [PIPELINE_DEFAULT_DESKTOP_ID]


def _click_in(harness: PipelineHarness, window_id: str) -> None:
    """The connected client's heartbeat reporting a click in ``window_id`` just now."""
    body = {
        "input_age_seconds": 0.0,
        "client_id": PIPELINE_CLIENT_ID,
        "input_windows": [
            {"window_id": window_id, "app": PIPELINE_STUB_APP_NAME, "kind": "input", "input_age_seconds": 0.0}
        ],
    }
    request = urllib.request.Request(
        f"{harness.base_url}/api/presence/heartbeat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 200


def _get_json(harness: PipelineHarness, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{harness.base_url}{path}", timeout=10) as response:
        return json.loads(response.read())


def _post_json(harness: PipelineHarness, path: str, headers: dict[str, str]) -> dict[str, Any]:
    """Post an empty body to the shell as a proxy delivers a page's request, with its identity header stamped."""
    request = urllib.request.Request(f"{harness.base_url}{path}", data=b"", headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())
