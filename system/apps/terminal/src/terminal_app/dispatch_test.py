import base64
import contextlib
import gzip
import os
import signal
import stat
import subprocess
from pathlib import Path

import pytest
from imbue.mngr.utils.polling import poll_until
from inline_snapshot import snapshot
from loguru import logger

from terminal_app.data_types import TerminalPaths
from terminal_app.dispatch import (
    ENDED_MISSING_FOLDER,
    ENDED_NOT_STARTED,
    build_session_command,
    build_ttyd_argv,
    install_dispatch_scripts,
    install_ttyd_web_client,
    load_ttyd_web_client,
    render_agent_script,
    render_dispatch_snippet,
    render_session_script,
    render_workdir_script,
    warn_if_oom_tag_script_is_missing,
)
from terminal_app.errors import UnsafeDispatchPathError
from terminal_app.pty_page import PTY_PAGE_SCRIPT, TERMINAL_ENDED_OSC
from terminal_app.testing import FakeTmux

_COMMANDS_DIR = Path("/home/user/workspace/data/.state/terminal/commands")
_SESSIONS_DIR = Path("/home/user/workspace/data/.state/terminal/sessions")
_OOM_TAG_SCRIPT = Path("/home/user/workspace/system/services/oom_priority/bin/oom_tag_service.py")


def test_dispatch_snippet_runs_the_keyed_script_under_the_commands_directory() -> None:
    assert render_dispatch_snippet(_COMMANDS_DIR) == snapshot("""\

KEY="${1:-}"
if [ -z "$KEY" ]; then
  exec bash
fi
SCRIPT="/home/user/workspace/data/.state/terminal/commands/$KEY.sh"
if [ -f "$SCRIPT" ]; then
  shift
  exec bash "$SCRIPT" "$@"
fi
echo "Unknown ttyd key: $KEY" >&2
read -r
exit 1
""")


def test_agent_script_attaches_to_the_prefixed_agent_session_as_a_viewer_when_marked() -> None:
    assert render_agent_script() == snapshot("""\
#!/bin/bash
# Attach to a mngr agent's tmux session window 0.
#
# If a session name is provided as $1, use "$MNGR_PREFIX$1" as the target
# session (so the Imbue Studio chat UI can deep-link to a specific sub-agent's
# terminal by passing the agent name). Otherwise fall back to the current
# tmux session -- useful when ttyd is invoked without args.
# $2 = "view" when the chat's window is being looked at on somebody else's desktop
#      (the multiplayer spec, section 8.3): the attach is read-only and tmux never sizes the
#      window by this client, as the session script attaches a viewer.
set -euo pipefail
if [ $# -gt 0 ] && [ -n "$1" ]; then
    TARGET_SESSION="${MNGR_PREFIX:-mngr-}$1"
else
    TARGET_SESSION=$(tmux display-message -p '#{session_name}')
fi
ATTACH_FLAGS=()
if [ "${2:-}" = "view" ]; then
    ATTACH_FLAGS=(-r -f ignore-size)
fi
unset TMUX
exec tmux attach "${ATTACH_FLAGS[@]}" -t "$TARGET_SESSION":0
""")


def test_workdir_script_opens_a_shell_in_the_directory() -> None:
    assert render_workdir_script() == snapshot("""\
#!/bin/bash
report_end() {
    printf '\\033]7790;%s;%s\\007' "$1" "$(printf '%s' "$2" | base64 | tr -d '\\n')"
    printf '%s\\r\\n' "$3"
    read -r || true
    exit 1
}

cd "$1" 2>/dev/null && exec bash
report_end missing-folder "$1" "The folder $1 does not exist."
""")


def test_session_script_attaches_by_recorded_id_and_creates_a_tagged_shell() -> None:
    assert render_session_script(_SESSIONS_DIR, _OOM_TAG_SCRIPT) == snapshot("""\
#!/bin/bash
# Attach to (or create) a named, in-memory tmux terminal session.
#
# Args (passed by the ttyd dispatch after the "session" key is consumed):
#   $1 = session name (e.g. "terminal-1"), the terminal's name
#   $2 = working directory to anchor a newly-created session in (may be "")
#   $3 = "view" when the window is being looked at on somebody else's desktop (the
#        multiplayer spec, section 8.3): the attach is read-only and tmux never sizes the
#        window by this client, so a viewer neither types into nor resizes the owner's terminal;
#        a viewer never creates the session
#
# The terminal app records the tmux session id and creation time of every
# terminal it created under the sessions directory, named by terminal; attaching
# by that id keeps the window on its session even after someone renamed the
# session inside tmux. When the id file is missing or lacks the id or the
# creation time, or the session under that id is gone or was created at another
# time (a container restart cleared the tmux server, whose successor hands the
# same ids out again), `tmux new-session -A` attaches when a session of that
# name exists and creates it otherwise, so the window comes back as a fresh
# shell. A created session runs the login shell through the memory-shedding
# tag, as the app's own creates do.
#
# A session the user ends goes back to ttyd, whose overlay offers to reconnect.
# When tmux says anything on stderr or exits non-zero instead (it can report a
# failure with status 0), the reason is told to the wrapper page: as the
# terminal not starting when that happened in its first seconds, else as the
# terminal having closed.
set -euo pipefail
SESSION_NAME="${1:-}"
WORKDIR="${2:-}"
ATTACH_FLAGS=()
if [ "${3:-}" = "view" ]; then
    ATTACH_FLAGS=(-r -f ignore-size)
fi
unset TMUX

if [ -z "$SESSION_NAME" ]; then
    exec bash
fi

report_end() {
    printf '\\033]7790;%s;%s\\007' "$1" "$(printf '%s' "$2" | base64 | tr -d '\\n')"
    printf '%s\\r\\n' "$3"
    read -r || true
    exit 1
}

run_tmux() {
    local started_at=$SECONDS
    # Read back through descriptors opened before the file is removed, so nothing is left in /tmp when ttyd hangs
    # the script up (every window close); tmux gets neither descriptor.
    local error_file
    error_file="$(mktemp)"
    exec 3>"$error_file" 4<"$error_file"
    rm -f "$error_file"
    local status=0
    tmux "$@" 2>&3 3>&- 4<&- || status=$?
    exec 3>&-
    local error
    error="$(cat <&4)"
    exec 4<&-
    if [ "$status" -eq 0 ] && [ -z "$error" ]; then
        exit 0
    fi
    error="${error:-tmux exited with status $status}"
    if [ $((SECONDS - started_at)) -lt 5 ]; then
        report_end not-started "$error" "This terminal couldn't start: $error"
    fi
    report_end ended "$error" "This terminal closed: $error"
}

# The id file holds the session id and its creation time: tmux reuses ids across servers, so
# only a session created when the file says was the terminal's.
SESSION_ID_FILE="/home/user/workspace/data/.state/terminal/sessions/$SESSION_NAME"
if [ -f "$SESSION_ID_FILE" ]; then
    SESSION_ID="$(sed -n 1p "$SESSION_ID_FILE" 2>/dev/null || true)"
    SESSION_CREATED="$(sed -n 2p "$SESSION_ID_FILE" 2>/dev/null || true)"
    if [ -n "$SESSION_ID" ] && [ -n "$SESSION_CREATED" ] && tmux has-session -t "$SESSION_ID" 2>/dev/null; then
        LIVE_CREATED="$(tmux display-message -p -t "$SESSION_ID" '#{session_created}' 2>/dev/null || true)"
        if [ "$LIVE_CREATED" = "$SESSION_CREATED" ]; then
            run_tmux attach-session "${ATTACH_FLAGS[@]}" -t "$SESSION_ID"
        fi
    fi
fi

# A viewer never creates the session; tmux resolves a bare name by unique prefix, so the name is given exactly,
# or a viewer of a lost terminal-1 would land on terminal-10.
if [ ${#ATTACH_FLAGS[@]} -gt 0 ]; then
    exec tmux attach-session "${ATTACH_FLAGS[@]}" -t "=$SESSION_NAME"
fi

WORKDIR_ARGS=()
if [ -n "$WORKDIR" ] && [ -d "$WORKDIR" ]; then
    WORKDIR_ARGS=(-c "$WORKDIR")
fi

run_tmux new-session -A -s "$SESSION_NAME" "${WORKDIR_ARGS[@]}" python3 /home/user/workspace/system/services/oom_priority/bin/oom_tag_service.py terminal-session bash -l
""")


def _ended_sequence(kind: str, detail: str) -> str:
    return f"\x1b]{TERMINAL_ENDED_OSC};{kind};{base64.b64encode(detail.encode()).decode()}\x07"


def _run_script(script_text: str, tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "script.sh"
    script.write_text(script_text)
    return subprocess.run(
        ["bash", str(script), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30
    )


def test_a_session_tmux_will_not_start_tells_the_wrapper_why_and_holds_the_pane(
    fake_tmux: FakeTmux, tmp_path: Path
) -> None:
    fake_tmux.refuse_creates()

    ran = _run_script(render_session_script(tmp_path / "sessions", _OOM_TAG_SCRIPT), tmp_path, "terminal-1", str(tmp_path))

    assert ran.returncode == 1
    assert ran.stdout.startswith(_ended_sequence(ENDED_NOT_STARTED, "fake tmux: refusing to create sessions"))
    assert "This terminal couldn't start: fake tmux: refusing to create sessions" in ran.stdout


def test_a_session_that_ends_cleanly_goes_back_to_ttyd_with_nothing_to_tell(
    fake_tmux: FakeTmux, tmp_path: Path
) -> None:
    ran = _run_script(render_session_script(tmp_path / "sessions", _OOM_TAG_SCRIPT), tmp_path, "terminal-1", str(tmp_path))

    assert ran.returncode == 0
    assert ran.stdout == ""
    assert fake_tmux.session_names() == ["terminal-1"]


def test_a_session_ttyd_hangs_up_leaves_no_file_behind(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    attached = tmp_path / "attached"
    fake_tmux = bin_dir / "tmux"
    fake_tmux.write_text(f'#!/bin/bash\ntouch "{attached}"\nexec sleep 30\n')
    fake_tmux.chmod(0o755)
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    # Where the script's temporary files go, on every platform (macOS's mktemp does not always follow TMPDIR).
    fake_mktemp = bin_dir / "mktemp"
    fake_mktemp.write_text(f'#!/bin/bash\nfile="{temp_dir}/tmp.$$"\n: > "$file"\necho "$file"\n')
    fake_mktemp.chmod(0o755)
    script = tmp_path / "script.sh"
    script.write_text(render_session_script(tmp_path / "sessions", _OOM_TAG_SCRIPT))
    environment = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    session = subprocess.Popen(
        ["bash", str(script), "terminal-1", str(tmp_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=environment,
        start_new_session=True,
    )
    try:
        assert poll_until(attached.exists, timeout=10.0, poll_interval=0.01)

        # What ttyd sends the dispatch script when the window's connection closes.
        session.send_signal(signal.SIGHUP)
        session.wait(timeout=10.0)

        assert list(temp_dir.iterdir()) == []
    finally:
        # The fake tmux outlives the script it was hung up with, as a real one would without its pty.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(session.pid, signal.SIGKILL)
        session.wait(timeout=10.0)


def test_a_workdir_that_is_not_there_tells_the_wrapper_the_folder_is_missing(tmp_path: Path) -> None:
    missing = tmp_path / "gone"

    ran = _run_script(render_workdir_script(), tmp_path, str(missing))

    assert ran.returncode == 1
    assert ran.stdout.startswith(_ended_sequence(ENDED_MISSING_FOLDER, str(missing)))


def _tmux_on(socket_path: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """Run ``tmux`` against the test's own server, by the socket the script under test resolves to."""
    return subprocess.run(
        ["tmux", "-S", str(socket_path), *arguments], capture_output=True, text=True, timeout=15.0
    )


def test_a_viewer_of_a_lost_session_never_lands_on_one_whose_name_merely_starts_the_same(
    tmp_path: Path, private_tmux_socket: Path
) -> None:
    """tmux resolves a bare ``-t`` name by unique prefix, so with only ``terminal-10`` live a viewer of a lost
    ``terminal-1`` would read somebody else's terminal; the viewer branch names the session exactly and fails
    instead (it never creates one). Probed on a private tmux server."""
    script = tmp_path / "session.sh"
    script.write_text(render_session_script(tmp_path / "sessions", tmp_path / "oom_tag_service.py"))
    started = _tmux_on(private_tmux_socket, ["new-session", "-d", "-s", "terminal-10", "sleep", "36281"])
    assert started.returncode == 0, started.stderr
    try:
        # The prefix match the exact target guards against: the bare name finds terminal-10, the exact one does not.
        assert _tmux_on(private_tmux_socket, ["has-session", "-t", "terminal-1"]).returncode == 0
        assert _tmux_on(private_tmux_socket, ["has-session", "-t", "=terminal-1"]).returncode != 0

        attached = subprocess.run(
            ["bash", str(script), "terminal-1", "", "view"], capture_output=True, text=True, timeout=15.0
        )
    finally:
        _tmux_on(private_tmux_socket, ["kill-session", "-t", "=terminal-10"])
    assert attached.returncode != 0
    assert "can't find session: terminal-1" in attached.stderr
    assert "terminal-10" not in attached.stderr


def test_a_directory_that_needs_shell_quoting_is_refused() -> None:
    with pytest.raises(UnsafeDispatchPathError, match="needs shell quoting"):
        render_dispatch_snippet(Path("/tmp/has space"))
    with pytest.raises(UnsafeDispatchPathError, match="needs shell quoting"):
        build_session_command(Path("/tmp/has space/oom_tag_service.py"))


def test_session_command_tags_the_login_shell_into_the_terminal_session_band() -> None:
    assert build_session_command(_OOM_TAG_SCRIPT) == [
        "python3",
        str(_OOM_TAG_SCRIPT),
        "terminal-session",
        "bash",
        "-l",
    ]


def test_a_missing_tag_wrapper_is_warned_about_and_a_present_one_is_not(
    tmp_path: Path,
) -> None:
    present = tmp_path / "oom_tag_service.py"
    present.write_text("")
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        warn_if_oom_tag_script_is_missing(present)
        assert captured == []
        warn_if_oom_tag_script_is_missing(tmp_path / "absent.py")
    finally:
        logger.remove(sink_id)

    assert len(captured) == 1
    assert "absent.py" in captured[0] and "will not start a shell" in captured[0]


def test_install_writes_executable_scripts_and_keeps_an_existing_workdir_script(
    terminal_paths: TerminalPaths,
) -> None:
    install_dispatch_scripts(terminal_paths, _OOM_TAG_SCRIPT)
    (terminal_paths.commands_dir / "workdir.sh").write_text(
        "#!/bin/bash\n# customised\n"
    )
    (terminal_paths.commands_dir / "agent.sh").write_text("stale")

    install_dispatch_scripts(terminal_paths, _OOM_TAG_SCRIPT)

    scripts = {path.name: path for path in terminal_paths.commands_dir.iterdir()}
    assert sorted(scripts) == ["agent.sh", "session.sh", "workdir.sh"]
    assert scripts["agent.sh"].read_text() == render_agent_script()
    assert scripts["session.sh"].read_text() == render_session_script(terminal_paths.sessions_dir, _OOM_TAG_SCRIPT)
    assert scripts["workdir.sh"].read_text() == "#!/bin/bash\n# customised\n"
    for script in scripts.values():
        assert script.stat().st_mode & stat.S_IXUSR


def test_install_ttyd_web_client_decompresses_the_patched_client(tmp_path: Path) -> None:
    destination = tmp_path / "commands" / "index.html"
    destination.parent.mkdir()

    assert install_ttyd_web_client(gzip.compress(b"<html>patched client</html>"), destination) is True
    assert destination.read_bytes() == b"<html>patched client</html>"


def test_install_ttyd_web_client_adds_the_phone_key_script_before_the_body_closes(tmp_path: Path) -> None:
    destination = tmp_path / "index.html"
    client = b"<html><body><p>a</p></body><!-- </body> in a comment --></body></html>"

    assert install_ttyd_web_client(gzip.compress(client), destination) is True

    assert destination.read_bytes() == (
        b"<html><body><p>a</p></body><!-- </body> in a comment -->"
        + f"<script>{PTY_PAGE_SCRIPT}</script>".encode()
        + b"</body></html>"
    )


def test_the_packaged_client_is_installed_with_the_phone_key_script(tmp_path: Path) -> None:
    compressed_client = load_ttyd_web_client(None)
    assert compressed_client is not None
    destination = tmp_path / "index.html"

    assert install_ttyd_web_client(compressed_client, destination) is True

    installed = destination.read_bytes()
    script = f"<script>{PTY_PAGE_SCRIPT}</script>".encode()
    assert installed.count(script) == 1
    # After the client's own bundle, so the bundle has run by the time the script does.
    assert installed.endswith(script + b"</body></html>")
    assert installed.replace(script, b"") == gzip.decompress(compressed_client)


def test_the_installed_client_turns_keyboard_suggestions_off_on_the_textarea_xterm_types_into(tmp_path: Path) -> None:
    compressed_client = load_ttyd_web_client(None)
    assert compressed_client is not None
    destination = tmp_path / "index.html"

    assert install_ttyd_web_client(compressed_client, destination) is True

    installed = destination.read_text()
    assert "const textarea = window.term?.textarea;" in installed
    assert 'textarea.setAttribute("autocomplete", "off");' in installed


def test_a_client_with_no_body_close_is_installed_as_it_is_with_a_warning(tmp_path: Path) -> None:
    destination = tmp_path / "index.html"
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        assert install_ttyd_web_client(gzip.compress(b"<html>no body close</html>"), destination) is True
    finally:
        logger.remove(sink_id)

    assert destination.read_bytes() == b"<html>no body close</html>"
    assert len(captured) == 1
    assert "without the phone keys" in captured[0]


def test_install_ttyd_web_client_falls_back_when_the_archive_will_not_decompress(tmp_path: Path) -> None:
    destination = tmp_path / "index.html"
    good = gzip.compress(b"<html>patched client</html>" * 100)
    broken_archives = {
        "not-gzip": b"not gzip at all",
        "truncated": good[: len(good) // 2],
        "corrupt": good[:20] + b"xx" + good[22:],
    }

    for name, contents in broken_archives.items():
        assert install_ttyd_web_client(contents, destination) is False, name
        assert not destination.exists(), name


def test_load_ttyd_web_client_reads_the_packaged_client_when_no_override_is_given() -> None:
    # The terminal serves the OSC 52-capable client the imbue-mngr-ttyd package ships; a
    # decompressible archive is what install_ttyd_web_client is then handed.
    compressed_client = load_ttyd_web_client(None)

    assert compressed_client is not None
    assert gzip.decompress(compressed_client).startswith(b"<!DOCTYPE html>")


def test_load_ttyd_web_client_reports_an_override_that_is_not_there(tmp_path: Path) -> None:
    assert load_ttyd_web_client(tmp_path / "absent.gz") is None


def test_load_ttyd_web_client_prefers_an_override_that_is_there(tmp_path: Path) -> None:
    override = tmp_path / "ttyd_index.html.gz"
    override.write_bytes(gzip.compress(b"<html>an operator's client</html>"))

    assert load_ttyd_web_client(override) == override.read_bytes()


def test_ttyd_argv_carries_the_port_the_client_and_the_dispatch() -> None:
    argv = build_ttyd_argv("ttyd", 7681, _COMMANDS_DIR / "index.html", _COMMANDS_DIR)

    assert argv[:9] == [
        "ttyd",
        "-p",
        "7681",
        "-a",
        "-t",
        "disableLeaveAlert=true",
        "-I",
        "/home/user/workspace/data/.state/terminal/commands/index.html",
        "-W",
    ]
    assert argv[9:] == ["bash", "-c", render_dispatch_snippet(_COMMANDS_DIR)]
    assert "-I" not in build_ttyd_argv("ttyd", 7681, None, _COMMANDS_DIR)
