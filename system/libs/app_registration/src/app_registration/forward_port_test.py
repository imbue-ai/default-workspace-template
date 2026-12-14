"""Tests for the app-port registry script.

The script upserts / removes entries in an apps.toml registry and validates
that the app name can serve as the leading label of a service origin hostname
(``<name>.host-<hex>.localhost`` locally; share hostnames follow the same
prefix rule on a longer base). We drive it end to end as a subprocess -- the
way supervisord and services invoke it -- with ``MINDS_APPS_FILE`` pointed at
a sandboxed registry.
"""

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from app_manifest.errors import InvalidManifestValueError
from app_manifest.manifest import TitleBarStyle, WindowSettings
from app_manifest.primitives import (
    RESERVED_APP_NAME_PREFIXES,
    RESERVED_APP_NAMES,
    DisplayName,
    describe_app_name_problem,
)
from app_manifest.registry import read_registry
from build_app_skill import scaffold_flask_lib

from app_registration import forward_port

_SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "forward_port.py"

# ``<name>-<8 lowercase base36 chars>``, with the name's underscores hyphenated:
# a label is a strict hostname label.
_LABEL_RE = re.compile(r"^[a-z0-9-]+-[a-z0-9]{8}$")


def _run(script_args: list[str], apps_file: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "MINDS_APPS_FILE": str(apps_file)}
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *script_args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _read_apps(apps_file: Path) -> list[dict[str, str]]:
    return tomllib.loads(apps_file.read_text()).get("apps", [])


def _icon_file_args(tmp_path: Path, markup: str) -> list[str]:
    icon_file = tmp_path / "icon.svg"
    icon_file.write_text(markup)
    return ["--icon-file", str(icon_file)]


_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M2 2h12v12H2z"/></svg>'
_OTHER_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/></svg>'


@pytest.mark.parametrize(
    "name",
    [
        "terminal",
        "browser",
        "my-app",
        "app2",
        "a",
        "openvscode-server-4",
        "system_interface",
    ],
)
def test_valid_names_register_and_are_persisted(tmp_path: Path, name: str) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", name, "--url", "http://localhost:7681", "--no-icon"], apps_file
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert rows[0]["name"] == name
    assert rows[0]["url"] == "http://localhost:7681"
    # A registered service gets an unguessable ``<name>-<rand>`` origin label
    # that is a valid hostname label: an underscore in the name is hyphenated.
    assert rows[0]["label"].startswith(name.replace("_", "-") + "-")
    assert _LABEL_RE.match(rows[0]["label"])


def test_legacy_underscore_label_survives_re_registration(tmp_path: Path) -> None:
    """A label minted before underscores were hyphenated stays as it is.

    Share links and bookmarks carry the label, so re-registering (every boot
    does) must not move a service to a new origin.
    """
    apps_file = tmp_path / "apps.toml"
    apps_file.write_text(
        '[[apps]]\nname = "system_interface"\nurl = "http://localhost:8000"\nlabel = "system_interface-abcd1234"\n'
    )
    result = _run(
        ["--name", "system_interface", "--url", "http://localhost:8001", "--no-icon"],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert rows[0]["url"] == "http://localhost:8001"
    assert rows[0]["label"] == "system_interface-abcd1234"


@pytest.mark.parametrize(
    "name",
    [
        "MyApp",
        "UPPER",
        "host-abc",
        "agent-abc",
        "-leading",
        "trailing-",
        "double--hyphen",
        "",
        "dot.name",
        "localhost",
    ],
)
def test_invalid_names_are_rejected_with_a_clear_error(
    tmp_path: Path, name: str
) -> None:
    apps_file = tmp_path / "apps.toml"
    # ``--name=<value>`` keeps argparse from eating a leading-hyphen name as
    # an option token, so every case exercises the validator itself.
    result = _run([f"--name={name}", "--url", "http://localhost:7681"], apps_file)
    assert result.returncode != 0
    assert "invalid app name" in result.stderr
    # A rejected name must never reach the registry.
    assert not apps_file.exists()


def test_remove_also_rejects_invalid_names(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(["--remove", "--name", "double--hyphen"], apps_file)
    assert result.returncode != 0
    assert "invalid app name" in result.stderr


def test_upsert_then_remove_round_trips(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"

    result = _run(
        ["--name", "web", "--url", "http://localhost:5000", "--no-icon"], apps_file
    )
    assert result.returncode == 0, result.stderr

    label_after_create = _read_apps(apps_file)[0]["label"]

    # Upsert of the same name updates the URL in place instead of appending,
    # and keeps the original label (a service's origin must be stable).
    result = _run(["--name", "web", "--url", "http://localhost:5001"], apps_file)
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert rows[0]["name"] == "web"
    assert rows[0]["url"] == "http://localhost:5001"
    assert rows[0]["label"] == label_after_create

    result = _run(["--remove", "--name", "web"], apps_file)
    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file) == []


def test_a_registration_that_changes_nothing_leaves_the_file_untouched(
    tmp_path: Path,
) -> None:
    """Re-registering identical values must not touch the registry at all.

    Every app re-registers on each start, and the watchers key off the file's
    mtime, so a program restarting in a loop used to make them re-announce every
    app in the registry several times a second (measured on a real workspace:
    46,371 rewrites in a day, fanned out to 602,823 service events).
    """
    apps_file = tmp_path / "apps.toml"
    args = ["--name", "web", "--url", "http://localhost:5000", "--no-icon"]
    assert _run(args, apps_file).returncode == 0

    before = apps_file.stat()
    contents_before = apps_file.read_text()

    for _ in range(3):
        result = _run(args, apps_file)
        assert result.returncode == 0, result.stderr

    after = apps_file.stat()
    assert (after.st_mtime_ns, after.st_ino) == (before.st_mtime_ns, before.st_ino)
    assert apps_file.read_text() == contents_before

    # A real change still lands.
    assert (
        _run(["--name", "web", "--url", "http://localhost:5001"], apps_file).returncode
        == 0
    )
    assert _read_apps(apps_file)[0]["url"] == "http://localhost:5001"
    assert apps_file.stat().st_ino != before.st_ino


def test_name_over_the_length_cap_is_rejected(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    too_long = "a" * 33
    result = _run(["--name", too_long, "--url", "http://localhost:7681"], apps_file)
    assert result.returncode != 0
    assert "invalid app name" in result.stderr
    assert not apps_file.exists()


def test_auth_name_is_reserved(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(["--name", "auth", "--url", "http://localhost:7681"], apps_file)
    assert result.returncode != 0
    assert "invalid app name" in result.stderr
    assert not apps_file.exists()


def test_the_machine_origins_name_is_reserved_from_every_app(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"

    by_command = _run(
        ["--name", "machine", "--url", "http://localhost:7681", "--internal"],
        apps_file,
    )
    assert by_command.returncode != 0
    assert "this name is reserved" in by_command.stderr
    with pytest.raises(forward_port.RegistrationError, match="this name is reserved"):
        forward_port.register(
            apps_file, "machine", "http://localhost:7681", internal=True
        )
    manifest = _write_manifest(
        tmp_path, 'name = "machine"\ndisplay_name = "Machine"\nicon = "icon.svg"\n'
    )
    with pytest.raises(forward_port.RegistrationError, match="this name is reserved"):
        forward_port.register_manifest(apps_file, manifest, "http://localhost:7681")
    assert not apps_file.exists()


def test_the_machine_origin_is_registered_as_an_internal_row_that_keeps_its_label(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file, "terminal", "http://localhost:7681", is_icon_declined=True
    )

    forward_port.register_machine_origin(apps_file, "http://host.docker.internal:1990")

    terminal, machine = _read_apps(apps_file)
    assert terminal["name"] == "terminal"
    assert machine == {
        "name": "machine",
        "url": "http://host.docker.internal:1990",
        "label": machine["label"],
        "internal": True,
    }
    assert re.fullmatch(r"machine-[a-z0-9]{8}", machine["label"])

    forward_port.register_machine_origin(apps_file, "http://127.0.0.1:1990")

    assert _read_apps(apps_file)[1] == {**machine, "url": "http://127.0.0.1:1990"}


def test_removing_the_machine_origin_takes_its_row_and_no_other(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file, "terminal", "http://localhost:7681", is_icon_declined=True
    )
    forward_port.register_machine_origin(apps_file, "http://host.docker.internal:1990")

    by_command = _run(["--remove", "--name", "machine"], apps_file)
    assert by_command.returncode != 0
    assert [app["name"] for app in _read_apps(apps_file)] == ["terminal", "machine"]

    forward_port.remove_machine_origin(apps_file)
    forward_port.remove_machine_origin(apps_file)

    assert [app["name"] for app in _read_apps(apps_file)] == ["terminal"]
    forward_port.remove_machine_origin(tmp_path / "no-registry.toml")
    assert not (tmp_path / "no-registry.toml").exists()


def test_register_from_an_icon_file_stores_the_contents_not_the_path(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    icon_file = tmp_path / "icon.svg"
    # A file on disk realistically has surrounding whitespace; the stored
    # markup is the stripped element.
    icon_file.write_text(f"\n{_ICON}\n")
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--icon-file",
            str(icon_file),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert rows[0]["icon"] == _ICON
    assert str(icon_file) not in apps_file.read_text()


def test_register_without_an_icon_omits_the_key(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--no-icon"], apps_file
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert "icon" not in rows[0]


def test_reregistering_without_an_icon_keeps_the_one_already_set(
    tmp_path: Path,
) -> None:
    """Services re-register on every restart, usually without repeating their
    icon; that must not silently drop the icon back to the generic glyph."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, _ICON),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr

    result = _run(["--name", "web", "--url", "http://localhost:8001"], apps_file)
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert rows[0]["url"] == "http://localhost:8001"
    assert rows[0]["icon"] == _ICON


def test_reregistering_with_an_icon_replaces_the_previous_one(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, _ICON),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr

    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, _OTHER_ICON),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert rows[0]["icon"] == _OTHER_ICON


def test_register_without_internal_omits_the_key(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--no-icon"], apps_file
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert "internal" not in rows[0]


def test_register_internal_marks_the_entry(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "files-preview", "--url", "http://localhost:8793", "--internal"],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert rows[0]["internal"] is True


def test_reregistering_without_internal_clears_a_previously_internal_entry(
    tmp_path: Path,
) -> None:
    """Unlike the icon, ``internal`` has no tri-state to preserve: a service's
    own registration call always passes the flag or always omits it, so every
    call is authoritative rather than sticky."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--internal"], apps_file
    )
    assert result.returncode == 0, result.stderr

    result = _run(["--name", "web", "--url", "http://localhost:8001"], apps_file)
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert "internal" not in rows[0]


def test_register_with_a_title_bar_sets_the_rows_window_and_a_later_call_without_one_clears_it(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file,
        "inbox-sketch",
        "http://localhost:8200",
        is_icon_declined=True,
        title_bar="preview",
    )
    assert _read_apps(apps_file)[0]["window"] == {"title_bar": "preview"}
    # The shell reads the row as a preview frame's window, every other window setting at its default.
    (row,) = read_registry(apps_file)
    assert row.window == WindowSettings(title_bar=TitleBarStyle.PREVIEW)

    forward_port.register(
        apps_file, "inbox-sketch", "http://localhost:8201", is_icon_declined=True
    )
    assert "window" not in _read_apps(apps_file)[0]


def test_register_without_program_omits_the_key(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--no-icon"], apps_file
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert "program" not in rows[0]


def test_register_with_program_stores_the_supervisord_program_name(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--no-icon",
            "--program",
            "web",
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert rows[0]["program"] == "web"


def test_reregistering_without_program_clears_a_previously_stored_one(
    tmp_path: Path,
) -> None:
    """Like ``internal`` (and unlike the icon), every registration call is
    authoritative about ``program``: a block that stops passing it must not
    leave a stale stop/start capability behind."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--no-icon",
            "--program",
            "web",
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr

    result = _run(["--name", "web", "--url", "http://localhost:8001"], apps_file)
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert "program" not in rows[0]


def test_an_empty_program_is_rejected(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--program", "  "],
        apps_file,
    )
    assert result.returncode != 0
    assert "program must not be empty" in result.stderr
    assert not apps_file.exists()


def test_program_cannot_be_combined_with_remove(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(["--remove", "--name", "web", "--program", "web"], apps_file)
    assert result.returncode != 0
    assert "cannot be combined with --remove" in result.stderr


def test_display_name_is_stored_and_authoritative_on_every_call(tmp_path: Path) -> None:
    """A manifest-less row reads as its raw service name unless a registration
    gives it a display name. Like ``internal`` and ``program``, every call is
    authoritative, so a re-registration that stops passing one cannot leave a
    label from an earlier boot behind."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "chat-preview",
            "--url",
            "http://localhost:8000",
            "--no-icon",
            "--display-name",
            "Chat (update-quieter)",
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file)[0]["display_name"] == "Chat (update-quieter)"

    result = _run(
        ["--name", "chat-preview", "--url", "http://localhost:8001"], apps_file
    )
    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    assert "display_name" not in rows[0]


@pytest.mark.parametrize("display_name", ["  ", "x" * 65])
def test_a_display_name_the_registry_cannot_hold_is_refused(
    tmp_path: Path, display_name: str
) -> None:
    """A row whose display name breaks the library's rule fails validation on
    read and is skipped, which hides the app altogether. Catch it here, where
    the caller can see it, instead."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--no-icon",
            "--display-name",
            display_name,
        ],
        apps_file,
    )
    assert result.returncode != 0
    assert "display_name must" in result.stderr
    assert not apps_file.exists()


def test_an_oversized_icon_is_rejected(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    padding = "0 " * forward_port.MAX_ICON_LENGTH
    oversized = f'<svg xmlns="http://www.w3.org/2000/svg"><path d="{padding}"/></svg>'
    assert len(oversized) > forward_port.MAX_ICON_LENGTH
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, oversized),
        ],
        apps_file,
    )
    assert result.returncode != 0
    assert "invalid icon" in result.stderr
    # A rejected icon must never reach the registry, not even as a bare row.
    assert not apps_file.exists()


@pytest.mark.parametrize(
    "payload",
    [
        "<div>not an svg</div>",
        "just some text",
        "<svg><unclosed></svg>",
        # Two elements is not "a single <svg> element".
        "<svg/><svg/>",
        '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>',
        # Anything that could execute or reach off the page.
        "<svg><script>alert(1)</script></svg>",
        '<svg onload="alert(1)"/>',
        '<svg><a href="javascript:alert(1)"><path d="M0 0"/></a></svg>',
        '<svg><image href="https://example.com/tracker.png"/></svg>',
        "<svg><style>* { display: none }</style></svg>",
    ],
)
def test_a_payload_that_is_not_a_safe_single_svg_is_rejected(
    tmp_path: Path, payload: str
) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, payload),
        ],
        apps_file,
    )
    assert result.returncode != 0
    assert "invalid icon" in result.stderr
    assert not apps_file.exists()


def test_a_non_svg_icon_file_is_refused(tmp_path: Path) -> None:
    png_file = tmp_path / "icon.png"
    png_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--icon-file",
            str(png_file),
        ],
        tmp_path / "apps.toml",
    )
    assert result.returncode != 0
    assert "must be an .svg file" in result.stderr


def test_a_bad_icon_file_does_not_brick_an_existing_apps_restart(
    tmp_path: Path,
) -> None:
    """A corrupted icon file fails a NEW registration, but an already-registered
    app must still restart: warn, register without it, keep the stored icon."""
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, _ICON),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr

    bad_file = tmp_path / "icon.svg"
    bad_file.write_text("<div>not an svg</div>")
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8001",
            "--icon-file",
            str(bad_file),
        ],
        apps_file,
    )
    assert result.returncode == 0, result.stderr
    assert "warning" in result.stderr.lower()
    rows = _read_apps(apps_file)
    assert rows[0]["url"] == "http://localhost:8001"
    assert rows[0]["icon"] == _ICON


def test_a_missing_icon_file_fails_loudly(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            "--icon-file",
            str(tmp_path / "nope.svg"),
        ],
        apps_file,
    )
    assert result.returncode != 0
    assert "does not exist" in result.stderr
    assert not apps_file.exists()


def test_every_carrier_of_the_reserved_name_set_holds_the_same_set() -> None:
    """Drift guard: two places in this repo carry the reserved-name set, because
    ``forward_port.py`` is stdlib-only by contract and cannot import the
    ``app_manifest`` library that owns it. Comparing the sets is what makes the
    copy safe; sampling names cannot, since any name absent from the sample is
    free to diverge. Every carrier this repo owns belongs here: one left out is
    one free to drift, which is the state this guard was written to end.

    A third carrier is the mngr repo's: ``SEED_APP_RESERVED_NAMES`` in
    ``apps/minds_evals/imbue/minds_evals/data_types.py``, copied from
    ``validate_service_name`` here so a seeded app's name can be checked before the
    workspace sees it. It lives outside this tree, so only a fix in mngr reaches it.
    """

    assert forward_port.RESERVED_NAMES == RESERVED_APP_NAMES
    assert forward_port.RESERVED_NAME_PREFIXES == RESERVED_APP_NAME_PREFIXES


def test_app_manifest_name_rule_is_identical_to_the_registration_rule() -> None:
    """Drift guard: the app_manifest library validates names on read with its
    own copy of this script's rule (the script is stdlib-only and cannot import
    the library). The two must accept and reject exactly the same names.

    The reserved sets are compared wholesale in the test above; these samples
    cover the rest of the rule -- pattern, length, prefixes -- where there is no
    finite set to compare.
    """
    names = (
        "web",
        "my-app2",
        "a",
        "app2",
        "openvscode-server-4",
        "x9-y",
        "system_interface",
        "under_score",
        "double--hyphen",
        "host-foo",
        "agent-foo",
        "localhost",
        "auth",
        "-lead",
        "trail-",
        "UPPER",
        "dot.name",
        "",
        "a" * 32,
        "a" * 33,
        "web\n",
    )
    for name in names:
        is_script_accepted = forward_port.validate_service_name(name) is None
        is_library_accepted = describe_app_name_problem(name) is None
        assert is_script_accepted == is_library_accepted, name


def test_app_manifest_display_name_rule_is_identical_to_the_registration_rule() -> None:
    """Drift guard, as for names: the library validates display names on read
    with its own copy of this script's rule, and a row it rejects is skipped
    rather than shown. The two must accept and reject exactly the same values."""
    values = ("Chat", "Chat (update-quieter)", " ", "", "  x  ", "x" * 64, "x" * 65)
    for value in values:
        is_script_accepted = forward_port.validate_display_name(value) is None
        try:
            DisplayName(value)
        except InvalidManifestValueError:
            is_library_accepted = False
        else:
            is_library_accepted = True
        assert is_script_accepted == is_library_accepted, value


def test_scaffold_name_rule_stays_a_subset_of_the_registration_rule() -> None:
    """Drift guard: the build-app scaffold's name validation must stay a
    subset of this script's, or the scaffold could mint an app whose
    ``forward_port.py`` registration then fails at runtime. (The scaffold is
    deliberately stricter -- letter-start, no underscores, its own reserved
    list -- but every name it accepts must register cleanly.)
    """
    names = (
        "web",
        "my-app2",
        "a",
        "app2",
        "openvscode-server-4",
        "x9-y",
        "double--hyphen",
        "host-foo",
        "agent-foo",
        "localhost",
        "terminal",
        "-lead",
        "trail-",
        "UPPER",
        "under_score",
        *sorted(forward_port.RESERVED_NAMES),
    )
    for name in names:
        # Run the scaffold's real check rather than a restatement of it: a
        # restatement goes stale the moment the check changes, which is the
        # failure this guard exists to catch.
        try:
            scaffold_flask_lib._validate_name(name)
        except SystemExit:
            continue
        assert forward_port.validate_service_name(name) is None, name


# manifests


def _write_manifest(tmp_path: Path, body: str, icon: str | None = _ICON) -> Path:
    app_dir = tmp_path / "app"
    app_dir.mkdir(exist_ok=True)
    if icon is not None:
        (app_dir / "icon.svg").write_text(icon)
    manifest = app_dir / "app.toml"
    manifest.write_text(body)
    return manifest


_FULL_MANIFEST = """
name = "files"
display_name = "Files"
description = "Browse and open the files in this workspace."
api_schema_path = "/api/schema"
icon = "icon.svg"
critical = false
stop_when_no_windows = true
uses_microphone = true
seeds_shortcuts = false
system = true
priority = "files"
launcher_rank = 20
window_closed_path = "/api/window-closed"
suggestion_settings_path = "/api/settings/suggestions"
cloud_connections_path = "/api/cloud-connections"
chat_message_path = "/api/chats/{chat_id}/message"
first_run_provider_step_path = "/api/first-run/provider-step"

[default_shortcut]
launch = "new"
mode = "focus"

[[launch_paths]]
id = "new"
label = "Files"
path = "/"
params = [{name = "path", label = "Path", required = false}]
text_param = "path"

[[launch_paths]]
id = "recent"
label = "Recent files"
path = "/recent"

[[launch_paths]]
id = "draft"
label = "Draft into a note"
path = "/api/intake"
method = "POST"
params = [{name = "message", label = "Draft", required = false}]
presets = {target = "current_note", is_draft = "true"}
draft_param = "message"

[[launch_paths]]
id = "mention"
label = "Mention someone"
path = "/api/intake"
method = "POST"
params = [{name = "message", label = "Mention", required = false}]
presets = {target = "lounge", is_draft = "true"}
mention_param = "message"

[[launch_paths]]
id = "app-chat"
label = "Chat about this app"
path = "/api/intake"
method = "POST"
params = [{name = "app", label = "App", required = true}, {name = "app_display_name", label = "App name", required = true}]
presets = {target = "app_chat"}
app_params = {name = "app", display_name = "app_display_name"}

[pin]
path = "/"
style = "avatar"
scope = "independent"
default_mode = "floating"

[window]
title_bar = "compact"
can_maximize = false
fits_content_height = true
opens_at = "bottom_left"
open_width = 260
open_height = 220

[[message_handlers]]
type = "minds:focus-chat"
path = "/api/focus-chat"

[[message_handlers]]
type = "open:file"
show = "{path}?view"
showing = ["{path}", "{path}/"]
reload_when_raised = true

[[keybindings]]
id = "rename"
label = "Rename the selected entry"
default_chords = ["f2"]

[[keybindings]]
id = "unbound"
label = "Something with no default"
"""


def test_manifest_registration_copies_every_field_onto_the_row(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "files"
    assert row["url"] == "http://localhost:8300"
    assert _LABEL_RE.match(row["label"])
    assert row["icon"] == _ICON
    assert row["display_name"] == "Files"
    assert "instances" not in row and "instances_url" not in row
    assert row["critical"] is False
    assert row["stop_when_no_windows"] is True
    assert row["uses_microphone"] is True
    assert row["seeds_shortcuts"] is False
    assert row["system"] is True
    assert row["priority"] == "files"
    assert row["program"] == "files"
    assert "internal" not in row
    assert row["default_shortcuts"] == [{"launch": "new", "mode": "focus"}]
    # Written in the order the contract spells the inline table (tomllib keeps file order).
    assert list(row["default_shortcuts"][0]) == ["launch", "mode"]
    assert row["launcher_rank"] == 20
    assert row["window"] == {
        "title_bar": "compact",
        "can_maximize": False,
        "fits_content_height": True,
        "opens_at": "bottom_left",
        "open_width": 260,
        "open_height": 220,
    }
    assert row["window_closed_path"] == "/api/window-closed"
    assert row["suggestion_settings_path"] == "/api/settings/suggestions"
    assert row["cloud_connections_path"] == "/api/cloud-connections"
    assert row["chat_message_path"] == "/api/chats/{chat_id}/message"
    assert row["first_run_provider_step_path"] == "/api/first-run/provider-step"
    assert row["description"] == "Browse and open the files in this workspace."
    assert row["api_schema_path"] == "/api/schema"
    assert "actions" not in row
    # The row carries each launch path's param NAMES (the launcher reads them), its presets, and its method, text,
    # draft, and mention params, and none of those keys at all for a launch path that declares none of them.
    assert row["launch_paths"] == [
        {
            "id": "new",
            "label": "Files",
            "path": "/",
            "params": ["path"],
            "text_param": "path",
        },
        {"id": "recent", "label": "Recent files", "path": "/recent"},
        {
            "id": "draft",
            "label": "Draft into a note",
            "path": "/api/intake",
            "method": "POST",
            "draft_param": "message",
            "params": ["message"],
            "presets": {"target": "current_note", "is_draft": "true"},
        },
        {
            "id": "mention",
            "label": "Mention someone",
            "path": "/api/intake",
            "method": "POST",
            "mention_param": "message",
            "params": ["message"],
            "presets": {"target": "lounge", "is_draft": "true"},
        },
        {
            "id": "app-chat",
            "label": "Chat about this app",
            "path": "/api/intake",
            "method": "POST",
            "params": ["app", "app_display_name"],
            "presets": {"target": "app_chat"},
            "app_params": {"name": "app", "display_name": "app_display_name"},
        },
    ]
    assert row["pin"] == {
        "path": "/",
        "style": "avatar",
        "scope": "independent",
        "default_mode": "floating",
    }
    assert row["message_handlers"] == [
        {"type": "minds:focus-chat", "path": "/api/focus-chat"},
        {
            "type": "open:file",
            "show": "{path}?view",
            "showing": ["{path}", "{path}/"],
            "reload_when_raised": True,
        },
    ]
    # Each keybinding carries its default chords, an empty list for one the manifest leaves unbound.
    assert row["keybindings"] == [
        {
            "id": "rename",
            "label": "Rename the selected entry",
            "default_chords": ["f2"],
        },
        {"id": "unbound", "label": "Something with no default", "default_chords": []},
    ]


def test_manifest_registration_copies_every_default_shortcut_of_an_array_and_clears_the_one_table_key(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    apps_file.write_text(
        '[[apps]]\nname = "screen"\nurl = "http://localhost:8400"\n'
        'default_shortcut = {launch = "screen", mode = "focus"}\n'
    )
    manifest = _write_manifest(
        tmp_path,
        'name = "screen"\ndisplay_name = "Screen"\nicon = "icon.svg"\n\n'
        '[[default_shortcut]]\nlaunch = "screen"\nmode = "focus"\n\n'
        '[[default_shortcut]]\nlaunch = "browser"\nmode = "new"\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8400"], apps_file
    )

    assert result.returncode == 0, result.stderr
    (row,) = _read_apps(apps_file)
    assert row["default_shortcuts"] == [
        {"launch": "screen", "mode": "focus"},
        {"launch": "browser", "mode": "new"},
    ]
    assert "default_shortcut" not in row


def test_manifest_registration_copies_only_the_pin_keys_the_manifest_wrote(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "files"\ndisplay_name = "Files"\nicon = "icon.svg"\n\n[pin]\npath = "/inbox"\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file)[0]["pin"] == {"path": "/inbox"}


def test_manifest_registration_copies_only_the_window_keys_the_manifest_wrote(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "files"\ndisplay_name = "Files"\nicon = "icon.svg"\n\n[window]\ncan_maximize = false\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file)[0]["window"] == {"can_maximize": False}


def test_manifest_registration_copies_the_theming_mode_and_leaves_it_off_an_app_without_one(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    (tmp_path / "chat").mkdir()
    (tmp_path / "notes").mkdir()
    themed = _write_manifest(
        tmp_path / "chat",
        'name = "chat"\ndisplay_name = "Chat"\nicon = "icon.svg"\n\n[theming]\nmode = "parts"\n',
    )
    plain = _write_manifest(
        tmp_path / "notes",
        'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n',
    )

    for manifest, port in ((themed, 8010), (plain, 8090)):
        result = _run(
            ["--manifest", str(manifest), "--url", f"http://localhost:{port}"],
            apps_file,
        )
        assert result.returncode == 0, result.stderr

    rows = {row["name"]: row for row in _read_apps(apps_file)}
    assert rows["chat"]["theming_mode"] == "parts"
    assert "theming_mode" not in rows["notes"]


@pytest.mark.parametrize(
    ("declaration", "expected_error"),
    [
        pytest.param(
            '[[launch_paths]]\nid = "new"\nlabel = "New"\n',
            "every launch path needs a string 'id', 'label', and 'path'",
            id="launch-path-without-a-path",
        ),
        pytest.param(
            'launch_paths = "new"\n',
            "launch_paths must be an array of tables",
            id="launch-paths-not-an-array",
        ),
        pytest.param(
            '[[launch_paths]]\nid = "new"\nlabel = "New"\npath = "/new"\nparams = [{label = "Path"}]\n',
            "every launch path param needs a string 'name'",
            id="launch-path-param-without-a-name",
        ),
        pytest.param(
            '[[launch_paths]]\nid = "new"\nlabel = "New"\npath = "/new"\ntext_param = 3\n',
            "a launch path's text_param must be a string",
            id="launch-path-text-param-not-a-string",
        ),
        pytest.param(
            '[[launch_paths]]\nid = "new"\nlabel = "New"\npath = "/new"\nmethod = 3\n',
            "a launch path's method must be a string",
            id="launch-path-method-not-a-string",
        ),
        pytest.param(
            '[[launch_paths]]\nid = "new"\nlabel = "New"\npath = "/new"\npresets = {target = 3}\n',
            "a launch path's presets must be a table of strings",
            id="launch-path-preset-not-a-string",
        ),
        pytest.param(
            '[default_shortcut]\nlaunch = 3\nmode = "focus"\n',
            "default_shortcut must be a table, or an array of tables, with string 'launch' and 'mode'",
            id="default-shortcut-launch-not-a-string",
        ),
        pytest.param(
            'default_shortcut = [{launch = "open", mode = "focus"}, "browser"]\n',
            "default_shortcut must be a table, or an array of tables, with string 'launch' and 'mode'",
            id="default-shortcut-array-entry-not-a-table",
        ),
        pytest.param(
            "default_shortcut = []\n",
            "default_shortcut, when declared, names at least one shortcut",
            id="default-shortcut-empty-array",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "minds:focus-chat"\n',
            "every message handler needs exactly one of a string 'path' or 'show'",
            id="message-handler-without-a-path-or-show",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "open:file"\npath = "/api/open"\nshow = "{path}"\n',
            "every message handler needs exactly one of a string 'path' or 'show'",
            id="message-handler-with-a-path-and-show",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "open:file"\nshow = "{path}"\nshowing = "{path}/"\n',
            "a message handler's showing must be an array of strings",
            id="message-handler-showing-not-an-array",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "open:file"\npath = "/api/open"\nshowing = ["{path}/"]\n',
            "a message handler gives 'showing' only beside 'show'",
            id="message-handler-showing-beside-a-path",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "open:file"\nshow = "{path}"\nreload_when_raised = "yes"\n',
            "a message handler's reload_when_raised must be a boolean",
            id="message-handler-reload-when-raised-not-a-boolean",
        ),
        pytest.param(
            '[[message_handlers]]\ntype = "open:file"\npath = "/api/open"\nreload_when_raised = true\n',
            "a message handler gives 'reload_when_raised' only beside 'show'",
            id="message-handler-reload-when-raised-beside-a-path",
        ),
        pytest.param(
            '[[keybindings]]\nid = "rename"\n',
            "every keybinding needs a string 'id' and 'label'",
            id="keybinding-without-a-label",
        ),
        pytest.param(
            '[[keybindings]]\nid = "rename"\nlabel = "Rename"\ndefault_chords = "f2"\n',
            "a keybinding's default_chords must be an array of strings",
            id="keybinding-default-chords-not-an-array",
        ),
        pytest.param(
            '[pin]\nstyle = "avatar"\n',
            "pin must be a table with a string 'path'",
            id="pin-without-a-path",
        ),
        pytest.param(
            '[pin]\npath = "/"\nscope = 7\n',
            "pin.scope must be a string",
            id="pin-scope-not-a-string",
        ),
        pytest.param(
            'window = "compact"\n',
            "window must be a table",
            id="window-not-a-table",
        ),
        pytest.param(
            "[window]\ntitle_bar = true\n",
            "window.title_bar must be a string",
            id="window-title-bar-not-a-string",
        ),
        pytest.param(
            '[window]\ncan_maximize = "no"\n',
            "window.can_maximize must be a boolean",
            id="window-can-maximize-not-a-boolean",
        ),
        pytest.param(
            "[window]\nfits_content_height = 1\n",
            "window.fits_content_height must be a boolean",
            id="window-fits-content-height-not-a-boolean",
        ),
        pytest.param(
            "[window]\nopens_at = 1\n",
            "window.opens_at must be a string",
            id="window-opens-at-not-a-string",
        ),
        pytest.param(
            "[window]\nopen_width = true\n",
            "window.open_width must be an integer",
            id="window-open-width-a-boolean",
        ),
        pytest.param(
            "[window]\nopen_height = 220.5\n",
            "window.open_height must be an integer",
            id="window-open-height-not-an-integer",
        ),
    ],
)
def test_manifest_registration_refuses_a_malformed_manifest_declaration(
    tmp_path: Path, declaration: str, expected_error: str
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        f'name = "files"\ndisplay_name = "Files"\nicon = "icon.svg"\n\n{declaration}',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    assert not apps_file.exists()


def test_manifest_registration_is_authoritative_on_every_call(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)
    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )
    assert result.returncode == 0, result.stderr
    label_after_create = _read_apps(apps_file)[0]["label"]

    # A changed manifest: fewer fields, a different display name, a different program.
    manifest.write_text(
        'name = "files"\ndisplay_name = "Files"\nicon = "icon.svg"\nprogram = "files-sidecar"\ncritical = true\n'
    )
    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8301"], apps_file
    )

    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert len(rows) == 1
    row = rows[0]
    assert row["label"] == label_after_create
    assert row["url"] == "http://localhost:8301"
    assert row["display_name"] == "Files"
    assert row["program"] == "files-sidecar"
    assert row["critical"] is True
    for stale_key in (
        "description",
        "api_schema_path",
        "instances",
        "instances_url",
        "stop_when_no_windows",
        "uses_microphone",
        "seeds_shortcuts",
        "system",
        "default_shortcut",
        "default_shortcuts",
        "actions",
        "launch_paths",
        "launcher_rank",
        "pin",
        "window",
        "window_closed_path",
        "suggestion_settings_path",
        "cloud_connections_path",
        "chat_message_path",
        "first_run_provider_step_path",
        "message_handlers",
        "keybindings",
    ):
        assert stale_key not in row, stale_key
    assert "priority" not in row


def test_a_manifest_registration_with_overrides_lasts_until_the_next_plain_one(
    tmp_path: Path,
) -> None:
    """build-app's mock frame hides the app it frames and keeps it running while only
    the frame has a window, without disturbing anything else on the row; the app's own
    next registration puts the manifest's values back."""
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)
    assert (
        _run(
            ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
        ).returncode
        == 0
    )
    plain_row = _read_apps(apps_file)[0]

    name = forward_port.register_manifest(
        apps_file,
        manifest,
        "http://localhost:8300",
        overrides={"internal": True, "stop_when_no_windows": False},
    )

    assert name == "files"
    overridden_row = _read_apps(apps_file)[0]
    assert overridden_row["internal"] is True
    assert overridden_row["stop_when_no_windows"] is False
    assert {
        key: value
        for key, value in overridden_row.items()
        if key not in {"internal", "stop_when_no_windows"}
    } == {
        key: value for key, value in plain_row.items() if key != "stop_when_no_windows"
    }

    forward_port.register_manifest(apps_file, manifest, "http://localhost:8300")

    assert _read_apps(apps_file)[0] == plain_row


def test_manifest_registration_with_a_matching_name_flag_is_accepted(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)

    result = _run(
        [
            "--manifest",
            str(manifest),
            "--name",
            "files",
            "--url",
            "http://localhost:8300",
        ],
        apps_file,
    )

    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file)[0]["name"] == "files"


def test_manifest_whose_name_differs_from_the_name_flag_is_refused(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)

    result = _run(
        [
            "--manifest",
            str(manifest),
            "--name",
            "other",
            "--url",
            "http://localhost:8300",
        ],
        apps_file,
    )

    assert result.returncode != 0
    assert "does not match the manifest's name" in result.stderr
    assert not apps_file.exists()


def test_an_internal_manifest_needs_no_icon_and_marks_the_row_internal(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "system_interface"\ndisplay_name = "Workspace"\ninternal = true\ncritical = true\npriority = "system_interface"\n',
        icon=None,
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8000"], apps_file
    )

    assert result.returncode == 0, result.stderr
    row = _read_apps(apps_file)[0]
    assert row["internal"] is True
    assert row["program"] == "system_interface"
    assert "icon" not in row


def test_a_manifest_with_an_invalid_name_is_refused(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path, 'name = "Bad Name"\ndisplay_name = "X"\nicon = "icon.svg"\n'
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode != 0
    assert "invalid app name" in result.stderr
    assert not apps_file.exists()


def test_a_description_over_the_registry_limit_is_refused_at_registration(
    tmp_path: Path,
) -> None:
    """A description the registry would reject has to fail here instead, where an
    agent sees the error: the row it would have written is skipped on read, which
    does not remove one line of the app, it removes the app."""
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "web"\ndisplay_name = "Web"\nicon = "icon.svg"\n'
        f'description = "{"x" * 259}"\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode != 0
    assert "description must be at most 200 characters, got 259" in result.stderr
    assert not apps_file.exists()


def test_a_description_holding_exactly_the_limit_registers(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    longest = "x" * forward_port.MAX_APP_DESCRIPTION_LENGTH
    manifest = _write_manifest(
        tmp_path,
        'name = "web"\ndisplay_name = "Web"\nicon = "icon.svg"\n'
        f'description = "{longest}"\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode == 0, result.stderr
    assert _read_apps(apps_file)[0]["description"] == longest


def test_a_multiline_description_is_refused(tmp_path: Path) -> None:
    """The row is one line by contract: a newline in it is the library's to reject
    reading the row, so it is this script's to reject writing it."""
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "web"\ndisplay_name = "Web"\nicon = "icon.svg"\n'
        'description = """one line\ntwo lines"""\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode != 0
    assert "description must be a single line" in result.stderr
    assert not apps_file.exists()


def test_a_manifest_with_a_wrongly_typed_field_is_refused(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(
        tmp_path,
        'name = "web"\ndisplay_name = "Web"\nicon = "icon.svg"\ncritical = "yes"\n',
    )

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode != 0
    assert "critical must be a boolean" in result.stderr


def test_a_manifest_registration_cannot_combine_the_per_flag_forms(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)

    result = _run(
        [
            "--manifest",
            str(manifest),
            "--url",
            "http://localhost:8300",
            "--program",
            "files",
        ],
        apps_file,
    )

    assert result.returncode != 0
    assert "--manifest cannot be combined" in result.stderr


def test_a_manifest_less_registration_writes_exactly_the_keys_it_always_has(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    result = _run(
        [
            "--name",
            "web",
            "--url",
            "http://localhost:8000",
            *_icon_file_args(tmp_path, _ICON),
            "--program",
            "web",
        ],
        apps_file,
    )

    assert result.returncode == 0, result.stderr
    assert set(_read_apps(apps_file)[0]) == {"name", "url", "label", "icon", "program"}


def test_a_manifest_missing_its_icon_file_does_not_brick_an_existing_apps_restart(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST)
    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )
    assert result.returncode == 0, result.stderr

    (manifest.parent / "icon.svg").unlink()
    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8301"], apps_file
    )

    assert result.returncode == 0, result.stderr
    assert "warning" in result.stderr.lower()
    row = _read_apps(apps_file)[0]
    assert row["url"] == "http://localhost:8301"
    assert row["icon"] == _ICON


_FOOTPRINT_TABLES = """
[[references]]
path = ".agents/skills/files-refresh"
note = "Reindexes the tree; calls POST /api/reindex"

[[references]]
path = "system/scripts/run_files.sh"

[scope]
exclude = ["system/apps/files/frontend/dist/**"]

[wiring]
programs = ["files-indexer"]
"""


def test_registration_ignores_the_manifests_references_and_scope_tables(
    tmp_path: Path,
) -> None:
    """The footprint tables describe an app for review and test passes, not for the runtime.

    Registration copies only the keys it owns, so a reference to something that has been
    deleted -- or any other footprint mistake -- can never crash-loop the app at start.
    """
    apps_file = tmp_path / "apps.toml"
    manifest = _write_manifest(tmp_path, _FULL_MANIFEST + _FOOTPRINT_TABLES)

    result = _run(
        ["--manifest", str(manifest), "--url", "http://localhost:8300"], apps_file
    )

    assert result.returncode == 0, result.stderr
    row = _read_apps(apps_file)[0]
    assert "references" not in row
    assert "scope" not in row
    assert "wiring" not in row
    # The keys the manifest does own still land, so this is not a vacuous pass.
    assert row["display_name"] == "Files"
    assert row["priority"] == "files"


# the stdlib writer


def test_the_writer_round_trips_an_icon_with_quotes_newlines_and_the_real_files_icon(
    tmp_path: Path,
) -> None:
    real_icon = (
        (Path(__file__).resolve().parents[4] / "apps" / "files" / "icon.svg")
        .read_text()
        .strip()
    )
    awkward_icon = '<svg xmlns="http://www.w3.org/2000/svg"\n  viewBox="0 0 24 24">\n\t<path d="M2 2h20"/>\\\n</svg>'
    apps: list[dict[str, object]] = [
        {
            "name": "files",
            "url": "http://localhost:8300",
            "label": "files-abcd1234",
            "icon": real_icon,
            "critical": True,
        },
        {
            "name": "web",
            "url": "http://localhost:8000",
            "label": "web-abcd1234",
            "icon": awkward_icon,
            "internal": True,
            "default_shortcuts": [{"launch": "new", "mode": "focus"}],
            "launch_paths": [
                {
                    "id": "new",
                    "label": 'Say "hi"',
                    "path": "/new",
                    "params": ["message", "account_id"],
                },
                {"id": "other", "label": "Other", "path": "/other"},
            ],
            "launcher_rank": 10,
        },
    ]

    rendered = forward_port.dump_registry(apps)

    assert tomllib.loads(rendered)["apps"] == apps


def test_the_writer_round_trips_a_preset_whose_name_is_not_a_bare_key() -> None:
    apps: list[dict[str, object]] = [
        {
            "name": "web",
            "url": "http://localhost:8000",
            "label": "web-abcd1234",
            "launch_paths": [
                {
                    "id": "new",
                    "label": "New",
                    "path": "/api/intake",
                    "method": "POST",
                    "presets": {
                        "target": "new_chat",
                        "a.b": "dotted",
                        'say "hi"': "quoted",
                        "with space": "true",
                    },
                }
            ],
        },
    ]

    rendered = forward_port.dump_registry(apps)

    assert tomllib.loads(rendered)["apps"] == apps


def test_the_writer_escapes_control_characters(tmp_path: Path) -> None:
    apps: list[dict[str, object]] = [
        {"name": "web", "url": "http://localhost:8000", "label": "bell\x07 and \x7f"}
    ]

    rendered = forward_port.dump_registry(apps)

    assert "\\u0007" in rendered and "\\u007F" in rendered
    assert tomllib.loads(rendered)["apps"] == apps


def test_the_writer_refuses_a_value_type_the_registry_never_holds() -> None:
    with pytest.raises(TypeError, match="cannot hold") as excinfo:
        forward_port.dump_registry([{"name": "web", "load": 0.5}])
    assert isinstance(excinfo.value, forward_port.RegistryError)
    # An array holds inline tables only; a bare string in one is refused the same way.
    with pytest.raises(TypeError, match="cannot hold an array element"):
        forward_port.dump_registry([{"name": "web", "launch_paths": ["new"]}])
    # An inline table's array holds strings only (a launch path's param names).
    with pytest.raises(TypeError, match="cannot hold an inline-table array element"):
        forward_port.dump_registry(
            [
                {
                    "name": "web",
                    "launch_paths": [
                        {"id": "new", "label": "New", "path": "/new", "params": [1]}
                    ],
                }
            ]
        )


def test_a_registry_whose_apps_are_not_tables_is_refused_by_name(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    apps_file.write_text("apps = [1]\n")

    with pytest.raises(ValueError, match="element that is not a table") as excinfo:
        forward_port._load_apps(apps_file)
    assert isinstance(excinfo.value, forward_port.MalformedRegistryError)
    assert str(apps_file) in str(excinfo.value)


def test_a_legacy_registry_written_by_tomlkit_is_read_and_rewritten_intact(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    apps_file.write_text(
        '[[apps]]\nname = "terminal"\nurl = "http://localhost:7681"\nlabel = "terminal-x7k9q2w1"\n\n'
        '[[apps]]\nname = "files"\nurl = "http://localhost:8300"\nlabel = "files-abcd1234"\n'
        'icon = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">\n<path d="M2 2h20v20H2z"/></svg>"""\n'
        'program = "files"\n'
    )

    result = _run(
        ["--name", "web", "--url", "http://localhost:8000", "--no-icon"], apps_file
    )

    assert result.returncode == 0, result.stderr
    rows = _read_apps(apps_file)
    assert [row["name"] for row in rows] == ["terminal", "files", "web"]
    assert (
        rows[1]["icon"]
        == '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">\n<path d="M2 2h20v20H2z"/></svg>'
    )
    assert rows[1]["label"] == "files-abcd1234"


def test_the_script_imports_under_an_isolated_stdlib_only_interpreter() -> None:
    # Every supervisord program line runs this script under a plain python3
    # before its own command, so registration must never depend on the venv.
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r}); from app_registration import forward_port; print(forward_port.DEFAULT_APPS_FILE)",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "data/.state/apps.toml"


def test_register_and_remove_in_process_edit_the_same_registry_as_the_script(
    tmp_path: Path,
) -> None:
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file,
        "preview-1",
        "http://localhost:9001",
        is_icon_declined=True,
        internal=True,
        display_name="Preview of Todo",
    )

    [row] = _read_apps(apps_file)
    assert (row["name"], row["url"], row["internal"], row["display_name"]) == (
        "preview-1",
        "http://localhost:9001",
        True,
        "Preview of Todo",
    )
    assert _run(["--remove", "--name", "preview-1"], apps_file).returncode == 0
    assert _read_apps(apps_file) == []

    forward_port.register(
        apps_file, "preview-2", "http://localhost:9002", is_icon_declined=True
    )
    forward_port.remove(apps_file, "preview-2")
    forward_port.remove(apps_file, "never-registered")
    assert _read_apps(apps_file) == []


def test_register_refuses_what_the_script_refuses(tmp_path: Path) -> None:
    apps_file = tmp_path / "apps.toml"

    with pytest.raises(forward_port.RegistrationError, match="invalid app name"):
        forward_port.register(
            apps_file, "Bad_Name-", "http://localhost:9001", is_icon_declined=True
        )
    with pytest.raises(forward_port.RegistrationError, match="has no icon"):
        forward_port.register(apps_file, "web", "http://localhost:9001")
    assert not apps_file.exists()


def test_the_registry_path_resolves_against_the_callers_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(forward_port.ENV_APPS_FILE, raising=False)
    assert forward_port.apps_file(tmp_path) == tmp_path / "data/.state/apps.toml"

    monkeypatch.setenv(forward_port.ENV_APPS_FILE, "elsewhere/apps.toml")
    assert forward_port.apps_file(tmp_path) == tmp_path / "elsewhere/apps.toml"

    monkeypatch.setenv(forward_port.ENV_APPS_FILE, str(tmp_path / "abs.toml"))
    assert forward_port.apps_file(Path("/unrelated")) == tmp_path / "abs.toml"
