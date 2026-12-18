import errno
import os
import threading
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
from app_registration import forward_port
from loguru import logger

from app_manifest.errors import AppRegistrationError
from app_manifest.errors import RegistryReadError
from app_manifest.manifest import ShortcutMode
from app_manifest.manifest import TitleBarStyle
from app_manifest.manifest import WindowOpensAt
from app_manifest.manifest import WindowSettings
from app_manifest.primitives import AppName
from app_manifest.primitives import AppUrl
from app_manifest.registry import read_origin_label
from app_manifest.registry import read_registry
from app_manifest.registry import register_app
from app_manifest.registry import register_app_now
from app_manifest.registry import register_or_retry_while_disk_full
from app_manifest.registry_location import DEFAULT_APPS_FILE
from app_manifest.registry_location import ENV_APPS_FILE
from app_manifest.registry_location import registry_path
from app_manifest.testing import APP_ICON_MARKUP


def test_a_missing_registry_is_empty(tmp_path: Path) -> None:
    assert read_registry(tmp_path / "apps.toml") == []


def test_a_manifest_less_row_reads_with_the_documented_defaults(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text('[[apps]]\nname = "web"\nurl = "http://localhost:5000"\nlabel = "web-abcd1234"\n')

    rows = read_registry(registry)

    assert len(rows) == 1
    row = rows[0]
    assert row.name == "web"
    assert row.url == "http://localhost:5000"
    assert row.label == "web-abcd1234"
    assert row.icon is None
    assert row.internal is False
    assert row.program is None
    assert row.display_name is None
    assert row.critical is False
    assert row.stop_when_no_windows is False
    assert row.uses_microphone is False
    assert row.seeds_shortcuts is True
    assert row.priority == "user"
    assert row.default_shortcuts == ()
    assert row.launch_paths == ()
    assert row.launcher_rank is None
    assert row.pin is None
    assert row.window == WindowSettings()
    assert row.window_closed_path is None
    assert row.suggestion_settings_path is None
    assert row.cloud_connections_path is None
    assert row.chat_message_path is None
    assert row.first_run_provider_step_path is None
    assert row.message_handlers == ()
    assert row.keybindings == ()


def test_a_manifest_row_reads_every_copied_field(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        "[[apps]]\n"
        'name = "files"\n'
        'url = "http://localhost:8300"\n'
        'label = "files-abcd1234"\n'
        f'icon = "{APP_ICON_MARKUP.replace(chr(34), chr(92) + chr(34))}"\n'
        'program = "files"\n'
        'display_name = "Files"\n'
        "critical = false\n"
        "stop_when_no_windows = true\n"
        "uses_microphone = true\n"
        "seeds_shortcuts = false\n"
        'priority = "files"\n'
        'default_shortcuts = [{launch = "new", mode = "focus"}, {launch = "recent", mode = "new"}]\n'
        'launch_paths = [{id = "new", label = "Files", path = "/", params = ["path"], text_param = "path"}, {id = "recent", label = "Recent", path = "/recent"}, {id = "draft", label = "Draft", path = "/api/intake", method = "POST", params = ["message"], presets = {target = "current_chat"}, draft_param = "message"}, {id = "app-chat", label = "Chat about this app", path = "/api/intake", method = "POST", params = ["app", "app_display_name", "message"], presets = {target = "app_chat"}, app_params = {name = "app", display_name = "app_display_name"}, text_param = "message"}]\n'
        "launcher_rank = 20\n"
        'pin = {path = "/", style = "avatar", scope = "independent", default_mode = "floating"}\n'
        'window = {title_bar = "compact", can_maximize = false, fits_content_height = true, opens_at = "bottom_left", '
        "open_width = 260, open_height = 220}\n"
        'window_closed_path = "/api/window-closed"\n'
        'suggestion_settings_path = "/api/settings/suggestions"\n'
        'cloud_connections_path = "/api/cloud-connections"\n'
        'chat_message_path = "/api/chats/{chat_id}/message"\n'
        'first_run_provider_step_path = "/api/first-run/provider-step"\n'
        'message_handlers = [{type = "minds:focus-chat", path = "/api/focus-chat"}, '
        '{type = "open:file", show = "{path}?view", showing = ["{path}", "{path}/"]}]\n'
        'keybindings = [{id = "rename", label = "Rename the selected entry", default_chords = ["f2"]}]\n'
    )

    rows = read_registry(registry)

    assert len(rows) == 1
    row = rows[0]
    assert row.icon == APP_ICON_MARKUP
    assert row.window_closed_path == "/api/window-closed"
    assert row.suggestion_settings_path == "/api/settings/suggestions"
    assert row.cloud_connections_path == "/api/cloud-connections"
    assert row.chat_message_path == "/api/chats/{chat_id}/message"
    assert row.first_run_provider_step_path == "/api/first-run/provider-step"
    assert row.stop_when_no_windows is True
    assert row.uses_microphone is True
    assert row.seeds_shortcuts is False
    assert row.window == WindowSettings(
        title_bar=TitleBarStyle.COMPACT,
        can_maximize=False,
        fits_content_height=True,
        opens_at=WindowOpensAt.BOTTOM_LEFT,
        open_width=260,
        open_height=220,
    )
    assert [(handler.type, handler.path, handler.show, handler.showing) for handler in row.message_handlers] == [
        ("minds:focus-chat", "/api/focus-chat", None, ()),
        ("open:file", None, "{path}?view", ("{path}", "{path}/")),
    ]
    assert [(action.id, action.label, action.default_chords) for action in row.keybindings] == [
        ("rename", "Rename the selected entry", ("f2",)),
    ]
    assert row.display_name == "Files"
    assert row.priority == "files"
    assert [(shortcut.launch, shortcut.mode) for shortcut in row.default_shortcuts] == [
        ("new", ShortcutMode.FOCUS),
        ("recent", ShortcutMode.NEW),
    ]
    assert [
        (launch_path.id, launch_path.label, launch_path.path, launch_path.params, launch_path.text_param)
        for launch_path in row.launch_paths
    ] == [
        ("new", "Files", "/", ("path",), "path"),
        ("recent", "Recent", "/recent", (), None),
        ("draft", "Draft", "/api/intake", ("message",), None),
        # The path about an app carries an ask's text in its text_param.
        ("app-chat", "Chat about this app", "/api/intake", ("app", "app_display_name", "message"), "message"),
    ]
    # A row without a method is a GET launch path.
    assert [
        (launch_path.method.value, launch_path.presets, launch_path.draft_param) for launch_path in row.launch_paths
    ] == [
        ("GET", {}, None),
        ("GET", {}, None),
        ("POST", {"target": "current_chat"}, "message"),
        ("POST", {"target": "app_chat"}, None),
    ]
    assert [launch_path.app_params for launch_path in row.launch_paths[:3]] == [None, None, None]
    assert row.launch_paths[3].app_params is not None
    assert (row.launch_paths[3].app_params.name, row.launch_paths[3].app_params.display_name) == (
        "app",
        "app_display_name",
    )
    assert row.launcher_rank == 20
    assert row.pin is not None
    assert (row.pin.path, row.pin.style.value, row.pin.scope.value, row.pin.default_mode.value) == (
        "/",
        "avatar",
        "independent",
        "floating",
    )


def test_a_row_registered_before_the_shortcut_list_reads_its_one_default_shortcut(tmp_path: Path) -> None:
    """A row an older registration wrote carries one ``default_shortcut`` table; it reads as a list of one."""
    registry = tmp_path / "apps.toml"
    registry.write_text(
        "[[apps]]\n"
        'name = "browser"\n'
        'url = "http://localhost:8200"\n'
        'program = "browser"\n'
        'default_shortcut = {launch = "new", mode = "focus"}\n'
        'launch_paths = [{id = "new", label = "Browser", path = "/new", method = "POST"}]\n'
    )

    (row,) = read_registry(registry)

    assert [(shortcut.launch, shortcut.mode) for shortcut in row.default_shortcuts] == [("new", ShortcutMode.FOCUS)]


def test_a_pin_on_a_row_reads_its_defaults_for_the_keys_the_manifest_left_out(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text('[[apps]]\nname = "web"\nurl = "http://localhost:5000"\npin = {path = "/"}\n')

    (row,) = read_registry(registry)

    assert row.pin is not None
    assert (row.pin.style.value, row.pin.scope.value, row.pin.default_mode.value) == ("plain", "linked", "bar")


def test_a_row_that_fails_validation_is_skipped_and_logged(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "good"\nurl = "http://localhost:5000"\n'
        '[[apps]]\nname = "bad"\nurl = "http://localhost:5001"\ncritical = "maybe"\n'
        '[[apps]]\nname = "Bad Name"\nurl = "http://localhost:5002"\n'
    )
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        rows = read_registry(registry)
    finally:
        logger.remove(sink_id)

    assert [row.name for row in rows] == ["good"]
    assert len(captured) == 2
    assert "bad" in captured[0] and "critical" in captured[0]
    assert "name" in captured[1]


def test_the_machine_origins_row_is_left_out_without_a_word(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    forward_port.register(registry, "good", "http://localhost:5000", is_icon_declined=True)
    forward_port.register_machine_origin(registry, "http://host.docker.internal:1990")
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        rows = read_registry(registry)
    finally:
        logger.remove(sink_id)

    assert [row.name for row in rows] == ["good"]
    assert captured == []


def test_unknown_keys_on_a_row_are_ignored(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text('[[apps]]\nname = "web"\nurl = "http://localhost:5000"\nfuture_key = "x"\n')

    assert [row.name for row in read_registry(registry)] == ["web"]


def test_an_unknown_key_in_a_rows_window_table_is_ignored(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "web"\nurl = "http://localhost:5000"\n'
        'window = {title_bar = "compact", can_maximize = false, future_setting = true}\n'
    )

    (row,) = read_registry(registry)

    assert row.window == WindowSettings(title_bar=TitleBarStyle.COMPACT, can_maximize=False)


def test_an_unparseable_registry_raises(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text("[[apps]\nname = \n")

    with pytest.raises(RegistryReadError, match="not valid TOML"):
        read_registry(registry)


def test_an_apps_key_that_is_not_an_array_raises(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text('apps = "nope"\n')

    with pytest.raises(RegistryReadError, match="array of tables"):
        read_registry(registry)


def test_registry_path_honours_the_environment_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    assert registry_path() == Path(DEFAULT_APPS_FILE)

    monkeypatch.setenv(ENV_APPS_FILE, "/elsewhere/apps.toml")
    assert registry_path() == Path("/elsewhere/apps.toml")


def test_read_origin_label_answers_the_registered_apps_label_and_nothing_for_an_unregistered_one(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "web"\nurl = "http://localhost:5000"\nlabel = "web-a1b2c3d4"\n'
        '[[apps]]\nname = "system_interface"\nurl = "http://localhost:8000"\nlabel = "system_interface-e5f6"\n'
    )

    assert read_origin_label(registry, AppName("system_interface")) == "system_interface-e5f6"
    assert read_origin_label(registry, AppName("web")) == "web-a1b2c3d4"
    assert read_origin_label(registry, AppName("absent")) == ""


def test_read_origin_label_of_an_unreadable_registry_is_empty_and_warns(tmp_path: Path) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text("[[apps]\nname = \n")
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        label = read_origin_label(registry, AppName("web"))
    finally:
        logger.remove(sink_id)

    assert label == ""
    assert len(captured) == 1
    assert "web" in captured[0] and "not valid TOML" in captured[0]


def test_register_app_writes_the_manifests_row(tmp_path: Path, registration_registry: Path) -> None:
    app_name = f"registered-{uuid4().hex[:8]}"
    (tmp_path / "icon.svg").write_text(APP_ICON_MARKUP)
    manifest_path = tmp_path / "app.toml"
    manifest_path.write_text(
        f'name = "{app_name}"\ndisplay_name = "Registered"\nicon = "icon.svg"\n'
        '[[launch_paths]]\nid = "new"\nlabel = "New"\npath = "/new"\n'
    )

    register_app(manifest_path, AppUrl("http://localhost:8300"))

    rows = read_registry(registration_registry)
    assert [row.name for row in rows] == [app_name]
    assert rows[0].url == "http://localhost:8300"
    assert rows[0].display_name == "Registered"
    assert [launch_path.id for launch_path in rows[0].launch_paths] == ["new"]


def test_register_app_carries_the_manifests_window_settings_onto_the_row(
    tmp_path: Path, registration_registry: Path
) -> None:
    manifests = {
        "panel": '[window]\ntitle_bar = "compact"\ncan_maximize = false\nfits_content_height = true\n',
        "wide": '[window]\ntitle_bar = "compact"\n',
        "no-maximize": "[window]\ncan_maximize = false\n",
        "fitted": "[window]\nfits_content_height = true\n",
        "corner": '[window]\nopens_at = "bottom_left"\nopen_width = 260\nopen_height = 220\n',
        "plain": "",
    }
    for port_offset, (name, window_table) in enumerate(manifests.items()):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "icon.svg").write_text(APP_ICON_MARKUP)
        (directory / "app.toml").write_text(
            f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n{window_table}'
        )
        register_app(directory / "app.toml", AppUrl(f"http://localhost:{8301 + port_offset}"))

    assert {row.name: row.window for row in read_registry(registration_registry)} == {
        "panel": WindowSettings(title_bar=TitleBarStyle.COMPACT, can_maximize=False, fits_content_height=True),
        "wide": WindowSettings(title_bar=TitleBarStyle.COMPACT),
        "no-maximize": WindowSettings(can_maximize=False),
        "fitted": WindowSettings(fits_content_height=True),
        "corner": WindowSettings(opens_at=WindowOpensAt.BOTTOM_LEFT, open_width=260, open_height=220),
        "plain": WindowSettings(),
    }


@pytest.mark.parametrize("register", [register_app, register_app_now], ids=["retrying", "now"])
def test_register_app_reports_the_refusal_of_a_bad_manifest(
    tmp_path: Path, registration_registry: Path, register: Callable[[Path, AppUrl], None]
) -> None:
    manifest_path = tmp_path / "app.toml"
    manifest_path.write_text('name = "Not A Name"\n')

    with pytest.raises(AppRegistrationError, match="invalid app name"):
        register(manifest_path, AppUrl("http://localhost:8300"))


def test_register_app_reports_a_registry_that_does_not_parse(tmp_path: Path, registration_registry: Path) -> None:
    (tmp_path / "icon.svg").write_text(APP_ICON_MARKUP)
    manifest_path = tmp_path / "app.toml"
    manifest_path.write_text('name = "registered"\ndisplay_name = "Registered"\nicon = "icon.svg"\n')
    registration_registry.write_text("[[apps]\nname = \n")

    with pytest.raises(AppRegistrationError, match="registration of"):
        register_app(manifest_path, AppUrl("http://localhost:8300"))


def _disk_full_refusal() -> AppRegistrationError:
    try:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    except OSError as e:
        refusal = AppRegistrationError(f"registration failed: {e}")
        refusal.__cause__ = e
        return refusal


class _FlakyRegistration:
    """A registration the disk refuses ``refusals`` times, then lands."""

    def __init__(self, refusals: list[AppRegistrationError]) -> None:
        self.refusals = refusals
        self.attempts = 0
        self.landed = threading.Event()

    def __call__(self) -> None:
        self.attempts += 1
        if self.refusals:
            raise self.refusals.pop(0)
        self.landed.set()


def test_a_registration_the_full_disk_refuses_lands_once_there_is_room() -> None:
    registration = _FlakyRegistration([_disk_full_refusal(), _disk_full_refusal(), _disk_full_refusal()])

    retry = register_or_retry_while_disk_full(
        registration, "app.toml", first_delay_seconds=0.01, max_delay_seconds=0.02
    )

    assert retry is not None
    retry.join(timeout=5)
    assert registration.landed.is_set()
    assert registration.attempts == 4


def test_a_registration_that_lands_at_once_starts_no_retry() -> None:
    registration = _FlakyRegistration([])

    assert register_or_retry_while_disk_full(registration, "app.toml") is None
    assert registration.attempts == 1


def test_a_refusal_other_than_a_full_disk_still_raises() -> None:
    registration = _FlakyRegistration([AppRegistrationError("invalid app name")])

    with pytest.raises(AppRegistrationError, match="invalid app name"):
        register_or_retry_while_disk_full(registration, "app.toml")


def test_the_retry_gives_up_on_a_refusal_other_than_a_full_disk() -> None:
    registration = _FlakyRegistration([_disk_full_refusal(), AppRegistrationError("invalid app name")])

    retry = register_or_retry_while_disk_full(registration, "app.toml", first_delay_seconds=0.01)

    assert retry is not None
    retry.join(timeout=5)
    assert not retry.is_alive()
    assert not registration.landed.is_set()
    assert registration.attempts == 2


def test_a_stopped_retry_ends_without_registering() -> None:
    registration = _FlakyRegistration([_disk_full_refusal()])
    stop = threading.Event()
    stop.set()

    retry = register_or_retry_while_disk_full(registration, "app.toml", stop=stop, first_delay_seconds=0.01)

    assert retry is not None
    retry.join(timeout=5)
    assert registration.attempts == 1
