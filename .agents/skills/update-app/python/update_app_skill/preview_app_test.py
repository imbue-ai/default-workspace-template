"""Tests for ``preview_app.py``.

Run via: ``uv run --no-sync pytest .agents/skills/update-app/python/update_app_skill/preview_app_test.py``

A recording ``Instances`` stands in for the shared ``serve_isolated_instance``: it
records each call and files the instance state the real ``up`` would, so the
resolution of a manifest's preview table, the registry copy, the one-pass guard, and
the sibling order are all asserted on the exact boots this script asks for.
``test_preview_app_lifecycle.py`` runs the real shared substrate instead.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from agents_shared.testing import add_linked_worktree

from update_app_skill import preview_app as mod
from update_app_skill import preview_boot as boot
from update_app_skill import route_check

_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 2h20v20H2z"/></svg>'

_CHAT_MANIFEST = """
name = "chat"
display_name = "Chat"
icon = "icon.svg"
critical = true
priority = "chat"

[[launch_paths]]
id = "new"
label = "New Chat"
path = "/new"

[preview]
command = ["chat-app", "--secondary"]
env = {CHAT_PORT = "{port:main}", CHAT_HOST = "{host}", CHAT_DATA_DIR = "{copy:data}"}
copies = {data = "data/.apps/chat"}
health_path = "/api/health"
open_path = "/?chat={key}"
open_path_takes_key = true
"""

_SHELL_MANIFEST = """
name = "system_interface"
display_name = "Workspace"
internal = true
critical = true
priority = "system_interface"

[preview]
command = ["system-interface", "--preview", "--state-dir", "{copy:state}"]
env = {SYSTEM_INTERFACE_PORT = "{port:main}", MINDS_APPS_FILE = "{registry}"}
copies = {state = "data/.state/system_interface"}
health_path = "/api/health"
"""

_NOTES_MANIFEST = """
name = "notes"
display_name = "Notes"
icon = "icon.svg"
"""


def _write_worktree(root: Path) -> Path:
    worktree = root / "worktree"
    for package, manifest in (
        ("chat", _CHAT_MANIFEST),
        ("system_interface", _SHELL_MANIFEST),
        ("notes", _NOTES_MANIFEST),
    ):
        app_dir = worktree / "system" / "apps" / package
        app_dir.mkdir(parents=True)
        (app_dir / "app.toml").write_text(manifest)
        (app_dir / "icon.svg").write_text(_ICON)
    return worktree


def _dump_registry(apps: list[dict[str, object]]) -> str:
    lines: list[str] = []
    for app in apps:
        lines.append("[[apps]]")
        for key, value in app.items():
            rendered = (
                json.dumps(value) if isinstance(value, str) else str(value).lower()
            )
            lines.append(f"{key} = {rendered}")
        lines.append("")
    return "\n".join(lines)


class _RecordingInstances(mod.Instances):
    """Records every boot and teardown, and files the state the real ``up`` would."""

    def __init__(
        self, repo_root: Path, next_port: int = 40000, failing_names: Sequence[str] = ()
    ) -> None:
        self.repo_root = repo_root
        self.specs: list[mod.InstanceSpec] = []
        self.downs: list[str] = []
        # The downs asked to close the windows still showing their instance.
        self.downs_closing_windows: list[str] = []
        self.next_port = next_port
        self.failing_names = set(failing_names)
        self.rebuilds: list[tuple[str, str | None]] = []
        self.ended_rebuilds: list[str] = []

    def _state_path(self, name: str) -> Path:
        return self.repo_root / mod.INSTANCES_ROOT / name / mod.INSTANCE_STATE_FILENAME

    def up(self, spec: mod.InstanceSpec, repo_root: Path) -> int:
        self.specs.append(spec)
        if spec.name in self.failing_names:
            return 1
        state_path = self._state_path(spec.name)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        self.next_port += 1
        window = spec.window
        services = (
            [window.service_name, window.preview_service_name]
            if window is not None
            else []
        )
        state_path.write_text(
            json.dumps(
                {
                    "cwd": str(spec.cwd),
                    "inner_port": self.next_port,
                    "services": services,
                }
            )
        )
        return 0

    def down(self, name: str, repo_root: Path, *, close_windows: bool) -> int:
        self.downs.append(name)
        if close_windows:
            self.downs_closing_windows.append(name)
        if name in self.failing_names:
            return 1
        state_path = self._state_path(name)
        if state_path.exists():
            state_path.unlink()
            state_path.parent.rmdir()
        return 0

    def mark_rebuilding(self, name: str, repo_root: Path, chat_id: str | None) -> int:
        self.rebuilds.append((name, chat_id))
        return 0

    def end_rebuilding(self, name: str, repo_root: Path) -> bool:
        self.ended_rebuilds.append(name)
        return any(rebuilt == name for rebuilt, _ in self.rebuilds)

    def ups(self) -> list[str]:
        return [spec.name for spec in self.specs]

    def up_spec(self, name: str) -> mod.InstanceSpec:
        return next(spec for spec in self.specs if spec.name == name)


def _shell_registry_copy(tmp_path: Path) -> Path:
    return mod._registry_copy_path(tmp_path, "system_interface")


def _shell_registry_rows(tmp_path: Path) -> dict[str, dict[str, object]]:
    rows = tomllib.loads(_shell_registry_copy(tmp_path).read_text())["apps"]
    return {row["name"]: row for row in rows}


def test_up_hands_the_manifests_table_to_the_shared_script_with_its_own_placeholders_filled(
    tmp_path: Path,
) -> None:
    worktree = _write_worktree(tmp_path)
    instances = _RecordingInstances(tmp_path)

    code = boot.up(
        "chat",
        worktree,
        tmp_path,
        instance_key="agent-1",
        instances=instances,
        dump_registry=_dump_registry,
    )

    assert code == 0
    # The shared substrate's placeholders pass through untouched.
    assert instances.up_spec("chat-preview") == mod.InstanceSpec(
        name="chat-preview",
        command=[*boot.LAUNCHER, "chat-app", "--secondary"],
        cwd=worktree,
        port_env_by_name={"main": None},
        env_overrides={
            "CHAT_PORT": "{port:main}",
            "CHAT_HOST": "{host}",
            "CHAT_DATA_DIR": "{copy:data}",
        },
        copy_sources={"data": "data/.apps/chat"},
        health_path="/api/health",
        window=mod.PreviewWindow(
            service_name="chat-preview-app",
            preview_service_name="chat-preview",
            title="Chat",
        ),
        inner_path="/?chat=agent-1",
        theming_mode=None,
        project=None,
    )


def test_the_launcher_syncs_the_worktree_frozen_then_becomes_the_app(
    tmp_path: Path,
) -> None:
    """The app replaces the launcher's shell, so no uv process stays its parent, and it
    runs from the worktree's own venv after a sync that never relocks."""
    worktree = tmp_path / "worktree"
    (worktree / ".venv" / "bin").mkdir(parents=True)
    app = worktree / ".venv" / "bin" / "app"
    app.write_text('#!/bin/sh\necho "$$ $VIRTUAL_ENV $*"\n')
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    uv = fake_bin / "uv"
    uv.write_text(f'#!/bin/sh\necho "$*" > {tmp_path / "uv-args"}\n')
    for script in (app, uv):
        script.chmod(0o755)

    process = subprocess.Popen(
        [*boot.LAUNCHER, "app", "--port", "1"],
        cwd=worktree,
        env={**os.environ, "PATH": f"{fake_bin}:/usr/bin:/bin"},
        stdout=subprocess.PIPE,
        text=True,
    )
    stdout, _ = process.communicate(timeout=30)

    assert process.returncode == 0
    assert (tmp_path / "uv-args").read_text().split() == [
        "sync",
        "--all-packages",
        "--frozen",
    ]
    assert stdout.split() == [str(process.pid), str(worktree / ".venv"), "--port", "1"]


def test_a_preview_that_opens_on_an_instance_needs_its_key(tmp_path: Path) -> None:
    worktree = _write_worktree(tmp_path)
    with pytest.raises(mod.PreviewError, match="--instance-key"):
        boot.up(
            "chat",
            worktree,
            tmp_path,
            instances=_RecordingInstances(tmp_path),
            dump_registry=_dump_registry,
        )


def test_an_app_with_no_table_previews_by_the_scaffold_convention(
    tmp_path: Path,
) -> None:
    worktree = _write_worktree(tmp_path)
    instances = _RecordingInstances(tmp_path)

    assert (
        boot.up(
            "notes",
            worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    spec = instances.up_spec("notes-preview")
    assert spec.env_overrides == {
        "NOTES_PORT": "{port:main}",
        "NOTES_HOST": "{host}",
        "NOTES_DATA_DIR": "{copy:data}",
    }
    assert spec.copy_sources == {"data": "data/.apps/notes"}
    assert spec.health_path == "/health"
    assert spec.inner_path == "/"
    assert spec.command == [*boot.LAUNCHER, "notes"]


def _worktree_of_a_live_checkout(tmp_path: Path) -> Path:
    """A linked git worktree of a checkout at ``tmp_path / "live"``, holding the fixture apps."""
    add_linked_worktree(tmp_path / "live", tmp_path / "worktree")
    return _write_worktree(tmp_path)


def _up_from_worktree(
    app_name: str,
    worktree: Path,
    instances: _RecordingInstances,
    *,
    is_private: bool = True,
    with_apps: Sequence[str] = (),
    instance_key: str | None = None,
) -> int:
    """``up`` run inside ``worktree``, so the worktree is its own repo root."""
    return boot.up(
        app_name,
        worktree,
        worktree,
        with_apps=with_apps,
        instance_key=instance_key,
        is_private=is_private,
        instances=instances,
        dump_registry=_dump_registry,
    )


def test_a_preview_booted_from_a_worktree_is_refused_unless_private(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    instances = _RecordingInstances(worktree)

    with pytest.raises(mod.PreviewError, match="pass --private"):
        _up_from_worktree("notes", worktree, instances, is_private=False)

    assert instances.specs == []


def test_a_private_instance_from_a_worktree_registers_nothing_and_reads_the_live_secrets(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    (worktree / "system" / "apps" / "notes" / "app.toml").write_text(
        _NOTES_MANIFEST
        + '\n[[secrets]]\nfile = "notes-api"\nvariables = ["NOTES_API_KEY"]\n'
    )
    instances = _RecordingInstances(worktree)

    assert _up_from_worktree("notes", worktree, instances) == 0

    spec = instances.up_spec("notes-preview")
    assert spec.window is None
    live = (tmp_path / "live").resolve()
    assert spec.command == [
        *boot.LAUNCHER,
        "python3",
        str(live / "system" / "scripts" / "with_secrets.py"),
        str(live / "data" / ".secrets" / "notes-api.env"),
        "--",
        "notes",
    ]


def test_a_private_chat_from_a_worktree_boots_without_an_instance_key(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    instances = _RecordingInstances(worktree)

    assert _up_from_worktree("chat", worktree, instances) == 0

    assert instances.up_spec("chat-preview").window is None


def test_a_private_shell_from_a_worktree_reads_the_live_checkouts_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(worktree)
    live_registry = tmp_path / "live" / "data" / ".state" / "apps.toml"
    live_registry.parent.mkdir(parents=True)
    live_registry.write_text(
        _dump_registry(
            [{"name": "chat", "url": "http://localhost:8010", "label": "chat-live"}]
        )
    )

    assert (
        _up_from_worktree("system_interface", worktree, _RecordingInstances(worktree))
        == 0
    )

    assert _shell_registry_rows(worktree)["chat"]["url"] == "http://localhost:8010"


def test_a_private_up_refuses_to_replace_a_preview_with_a_window_but_replaces_a_private_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _write_worktree(tmp_path)
    instances = _RecordingInstances(tmp_path)

    def _up_notes(*, is_private: bool) -> int:
        return boot.up(
            "notes",
            worktree,
            tmp_path,
            is_private=is_private,
            instances=instances,
            dump_registry=_dump_registry,
        )

    assert _up_notes(is_private=False) == 0
    assert _up_notes(is_private=True) == 1
    assert "closing the user's window" in capsys.readouterr().err
    assert instances.ups() == ["notes-preview"]

    assert mod.down("notes", tmp_path, instances=instances) == 0
    assert _up_notes(is_private=True) == 0
    assert _up_notes(is_private=True) == 0
    assert instances.ups() == ["notes-preview"] * 3


def test_a_private_instance_cannot_frame_siblings(tmp_path: Path) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    instances = _RecordingInstances(worktree)

    with pytest.raises(mod.PreviewError, match="registers none"):
        _up_from_worktree(
            "system_interface",
            worktree,
            instances,
            with_apps=["chat"],
            instance_key="agent-1",
        )

    assert instances.specs == []


def test_an_app_that_runs_under_secret_files_previews_under_the_same_wrapper(
    tmp_path: Path,
) -> None:
    """The live program reads its declared secrets only through with_secrets.py, so the
    preview must too, from the live repo's data/ (an editing worktree has none)."""
    worktree = _write_worktree(tmp_path)
    (worktree / "system" / "apps" / "notes" / "app.toml").write_text(
        _NOTES_MANIFEST
        + '\n[[secrets]]\nfile = "notes-api"\nvariables = ["NOTES_API_KEY"]\n'
        + '\n[[secrets]]\nfile = "notes-mail"\nvariables = ["NOTES_MAIL_TOKEN"]\n'
    )
    instances = _RecordingInstances(tmp_path)

    assert (
        boot.up(
            "notes",
            worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    wrapper = str(tmp_path / "system" / "scripts" / "with_secrets.py")
    assert instances.up_spec("notes-preview").command == [
        *boot.LAUNCHER,
        "python3",
        wrapper,
        str(tmp_path / "data" / ".secrets" / "notes-api.env"),
        "--",
        "python3",
        wrapper,
        str(tmp_path / "data" / ".secrets" / "notes-mail.env"),
        "--",
        "notes",
    ]


def test_a_shell_preview_boots_its_siblings_first_and_frames_them_through_a_registry_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))

    # The sibling's own registration lands in the live registry when it boots; stand in for it.
    class _RegisteringInstances(_RecordingInstances):
        def up(self, spec: mod.InstanceSpec, repo_root: Path) -> int:
            code = super().up(spec, repo_root)
            if spec.name == "chat-preview":
                live_registry.write_text(
                    _dump_registry(
                        [
                            {
                                "name": "chat",
                                "url": "http://localhost:8010",
                                "label": "chat-live",
                            },
                            {
                                "name": "terminal",
                                "url": "http://localhost:7681",
                                "label": "terminal-live",
                            },
                            {
                                "name": "chat-preview-app",
                                "url": "http://localhost:40001",
                                "label": "chat-preview-x1y2",
                            },
                        ]
                    )
                )
            return code

    instances = _RegisteringInstances(tmp_path)
    code = boot.up(
        "system_interface",
        worktree,
        tmp_path,
        with_apps=["chat"],
        instance_key="agent-1",
        chat_id="chat-a",
        instances=instances,
        dump_registry=_dump_registry,
    )

    assert code == 0
    assert instances.ups() == ["chat-preview", "system_interface-preview"]
    shell_spec = instances.up_spec("system_interface-preview")
    # The answer buttons are on the window the user opens; the sibling framed inside it carries none.
    assert shell_spec.window is not None and shell_spec.window.chat_id == "chat-a"
    chat_window = instances.up_spec("chat-preview").window
    assert chat_window is not None and chat_window.chat_id is None
    assert shell_spec.env_overrides["MINDS_APPS_FILE"] == str(
        _shell_registry_copy(tmp_path)
    )
    rows = _shell_registry_rows(tmp_path)
    # The chat's row points at its preview, under the preview's own origin label; the rest is live.
    assert rows["chat"]["url"] == "http://127.0.0.1:40001"
    assert rows["chat"]["label"] == "chat-preview-x1y2"
    assert rows["terminal"] == {
        "name": "terminal",
        "url": "http://localhost:7681",
        "label": "terminal-live",
    }
    assert (
        mod.live_preview_url(tmp_path, "system_interface") == "http://127.0.0.1:40002"
    )


def test_another_passs_preview_of_the_same_app_is_refused_and_the_same_worktrees_is_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _write_worktree(tmp_path)
    instances = _RecordingInstances(tmp_path)
    assert (
        boot.up(
            "notes",
            worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    other_worktree = tmp_path / "other"
    assert (
        boot.up(
            "notes",
            other_worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 1
    )
    assert "another pass's preview" in capsys.readouterr().err
    assert instances.ups() == ["notes-preview"]
    # A re-run from the same worktree is the normal retry path.
    assert (
        boot.up(
            "notes",
            worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )
    assert instances.ups() == ["notes-preview", "notes-preview"]


@pytest.mark.parametrize("close_windows", [False, True])
def test_down_tears_down_the_siblings_it_booted_and_drops_the_registry_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, close_windows: bool
) -> None:
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    live_registry.write_text(
        _dump_registry(
            [{"name": "chat-preview-app", "url": "http://localhost:1", "label": "p"}]
        )
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))
    instances = _RecordingInstances(tmp_path)
    assert (
        boot.up(
            "system_interface",
            worktree,
            tmp_path,
            with_apps=["chat"],
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )
    registry_copy = _shell_registry_copy(tmp_path)
    assert registry_copy.exists()
    instances.downs.clear()

    assert (
        mod.down(
            "system_interface",
            tmp_path,
            instances=instances,
            close_windows=close_windows,
        )
        == 0
    )

    assert instances.downs == ["system_interface-preview", "chat-preview"]
    assert instances.downs_closing_windows == (instances.downs if close_windows else [])
    assert not registry_copy.exists()
    assert mod.live_preview_url(tmp_path, "chat") is None


def test_a_re_run_down_reaches_a_sibling_that_would_not_come_down_the_first_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sibling refused under its open window is still reached by the re-run its refusal asks for."""
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    live_registry.write_text(
        _dump_registry(
            [{"name": "chat-preview-app", "url": "http://localhost:1", "label": "p"}]
        )
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))
    instances = _RecordingInstances(tmp_path)
    _up_shell_with_chat(tmp_path, worktree, instances)
    instances.failing_names.add("chat-preview")

    assert mod.down("system_interface", tmp_path, instances=instances) == 1
    assert mod.live_preview_url(tmp_path, "system_interface") is None
    assert mod.live_preview_url(tmp_path, "chat") is not None

    instances.failing_names.clear()
    instances.downs.clear()
    assert (
        mod.down("system_interface", tmp_path, instances=instances, close_windows=True)
        == 0
    )

    assert instances.downs == ["system_interface-preview", "chat-preview"]
    assert mod.live_preview_url(tmp_path, "chat") is None
    assert not (
        tmp_path
        / mod.INSTANCES_ROOT
        / f"system_interface-preview{mod.PREVIEW_STATE_SUFFIX}"
    ).exists()


def test_a_re_up_without_siblings_still_tears_down_the_ones_an_earlier_up_booted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The earlier ``--with`` sibling is still running, and the record is ``down``'s only way to it."""
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    live_registry.write_text(
        _dump_registry(
            [{"name": "chat-preview-app", "url": "http://localhost:1", "label": "p"}]
        )
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))
    instances = _RecordingInstances(tmp_path)
    for with_apps in (["chat"], []):
        assert (
            boot.up(
                "system_interface",
                worktree,
                tmp_path,
                with_apps=with_apps,
                instance_key="agent-1",
                instances=instances,
                dump_registry=_dump_registry,
            )
            == 0
        )
    instances.downs.clear()

    assert mod.down("system_interface", tmp_path, instances=instances) == 0

    assert instances.downs == ["system_interface-preview", "chat-preview"]


def test_a_failed_sibling_stops_the_boot_before_the_app_itself(tmp_path: Path) -> None:
    worktree = _write_worktree(tmp_path)
    instances = _RecordingInstances(tmp_path, failing_names=["chat-preview"])

    assert (
        boot.up(
            "system_interface",
            worktree,
            tmp_path,
            with_apps=["chat"],
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 1
    )
    assert instances.ups() == ["chat-preview"]


def test_a_failed_boot_keeps_the_record_of_the_siblings_it_booted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sibling names live only in the preview record, so a failed boot must not drop it."""
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    live_registry.write_text(
        _dump_registry(
            [{"name": "chat-preview-app", "url": "http://localhost:1", "label": "p"}]
        )
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))
    instances = _RecordingInstances(
        tmp_path, failing_names=["system_interface-preview"]
    )

    assert (
        boot.up(
            "system_interface",
            worktree,
            tmp_path,
            with_apps=["chat"],
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 1
    )
    instances.downs.clear()
    instances.failing_names.clear()

    assert mod.down("system_interface", tmp_path, instances=instances) == 0
    assert instances.downs == ["system_interface-preview", "chat-preview"]


def test_check_boots_a_private_instance_makes_the_calls_and_takes_it_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    instances = _RecordingInstances(worktree)
    urls: list[str] = []

    def answer(method: str, url: str, body: bytes | None) -> tuple[int, str]:
        urls.append(url)
        return 200, '{"notes": []}'

    code = route_check.check(
        "notes",
        worktree,
        worktree,
        ["GET /api/notes"],
        instances=instances,
        sender=answer,
    )

    assert code == 0
    assert instances.up_spec("notes-preview").window is None
    assert urls == ["http://127.0.0.1:40001/api/notes"]
    assert instances.downs == ["notes-preview"]
    assert '1. GET /api/notes -> 200 {"notes": []}' in capsys.readouterr().out


def test_check_takes_the_instance_down_when_a_call_fails_and_boots_nothing_for_a_malformed_one(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    instances = _RecordingInstances(worktree)

    def refuse(method: str, url: str, body: bytes | None) -> tuple[int, str]:
        raise ConnectionRefusedError("connection refused")

    assert (
        route_check.check(
            "notes",
            worktree,
            worktree,
            ["GET /api/notes"],
            instances=instances,
            sender=refuse,
        )
        == 1
    )
    assert instances.downs == ["notes-preview"]

    with pytest.raises(mod.PreviewError):
        route_check.check(
            "notes", worktree, worktree, ["notes"], instances=instances, sender=refuse
        )
    assert instances.ups() == ["notes-preview"]


def test_main_routes_the_verbs(tmp_path: Path) -> None:
    assert mod.main(["down", "--app", "notes", "--repo-root", str(tmp_path)]) == 0
    assert (
        mod.main(
            [
                "up",
                "--app",
                "notes",
                "--worktree",
                str(tmp_path / "nowhere"),
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 1
    )


def test_a_rebuild_is_shown_in_the_previews_own_frame_as_the_chat_doing_it(
    tmp_path: Path,
) -> None:
    instances = _RecordingInstances(tmp_path)

    assert mod.rebuilding("notes", tmp_path, chat_id="chat-a", instances=instances) == 0

    assert instances.rebuilds == [("notes-preview", "chat-a")]
    assert mod.rebuilt("notes", tmp_path, instances=instances) == 0
    assert instances.ended_rebuilds == ["notes-preview"]
    # With no preview up there is no frame to show the rebuild in.
    assert mod.main(["rebuilding", "--app", "notes", "--repo-root", str(tmp_path)]) == 1
    assert mod.main(["rebuilt", "--app", "notes", "--repo-root", str(tmp_path)]) == 0


def test_a_refusal_from_the_script_run_directly_is_a_message_not_a_traceback(
    tmp_path: Path,
) -> None:
    """Run as a script, the module is ``__main__``, which must still catch the refusals the
    modules it imports raise."""
    refused = subprocess.run(
        [
            sys.executable,
            mod.__file__,
            "up",
            "--app",
            "notes",
            "--worktree",
            str(tmp_path / "nowhere"),
            "--repo-root",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert refused.returncode == 1
    assert refused.stderr.startswith("preview: ")
    assert "Traceback" not in refused.stderr


def _up_shell_with_chat(
    tmp_path: Path, worktree: Path, instances: _RecordingInstances
) -> None:
    assert (
        boot.up(
            "system_interface",
            worktree,
            tmp_path,
            with_apps=["chat"],
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )


def test_re_upping_a_framed_sibling_on_its_own_moves_the_shells_registry_copy_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell preview reads its siblings' URLs from a copy written when it booted and watches
    that file, so a chat re-upped alone (new ports) has to be written into it, or the shell
    keeps framing a port nothing listens on."""
    worktree = _write_worktree(tmp_path)
    live_registry = tmp_path / "apps.toml"
    live_registry.write_text(
        _dump_registry(
            [
                {"name": "chat", "url": "http://localhost:8010", "label": "chat-live"},
                {
                    "name": "chat-preview-app",
                    "url": "http://localhost:1",
                    "label": "chat-preview-x1y2",
                },
            ]
        )
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(live_registry))
    instances = _RecordingInstances(tmp_path)
    _up_shell_with_chat(tmp_path, worktree, instances)
    first_chat_url = mod.live_preview_url(tmp_path, "chat")
    assert _shell_registry_rows(tmp_path)["chat"]["url"] == first_chat_url

    assert (
        boot.up(
            "chat",
            worktree,
            tmp_path,
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    second_chat_url = mod.live_preview_url(tmp_path, "chat")
    assert second_chat_url != first_chat_url
    rows = _shell_registry_rows(tmp_path)
    assert rows["chat"]["url"] == second_chat_url
    assert rows["chat"]["label"] == "chat-preview-x1y2"

    # Taken down on its own, the chat's row goes back to the live chat.
    assert (
        mod.down("chat", tmp_path, instances=instances, dump_registry=_dump_registry)
        == 0
    )
    live_chat_row = {
        "name": "chat",
        "url": "http://localhost:8010",
        "label": "chat-live",
    }
    assert _shell_registry_rows(tmp_path)["chat"] == live_chat_row

    # Re-upped as a private instance, the chat has no origin the shell could frame it at.
    assert (
        boot.up(
            "chat",
            worktree,
            tmp_path,
            instance_key="agent-1",
            is_private=True,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )
    assert _shell_registry_rows(tmp_path)["chat"] == live_chat_row
    assert mod.down("chat", tmp_path, instances=instances) == 0
    # The shell's own record still names the chat, so a later ``down`` of the shell is unchanged.
    assert mod._recorded_siblings(tmp_path, "system_interface") == ["chat"]


def test_a_framed_siblings_re_up_rewrites_the_shells_copy_from_the_live_registry_whatever_the_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _write_worktree(tmp_path)
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    live_registry = tmp_path / "data" / ".state" / "apps.toml"
    live_registry.parent.mkdir(parents=True)
    live_registry.write_text(
        _dump_registry(
            [
                {"name": "chat", "url": "http://localhost:8010", "label": "chat-live"},
                {
                    "name": "terminal",
                    "url": "http://localhost:7681",
                    "label": "terminal-live",
                },
                {
                    "name": "chat-preview-app",
                    "url": "http://localhost:1",
                    "label": "chat-preview-x1y2",
                },
            ]
        )
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    instances = _RecordingInstances(tmp_path)
    _up_shell_with_chat(tmp_path, worktree, instances)

    assert (
        boot.up(
            "chat",
            worktree,
            tmp_path,
            instance_key="agent-1",
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    rows = _shell_registry_rows(tmp_path)
    assert rows["chat"]["url"] == mod.live_preview_url(tmp_path, "chat")
    assert rows["terminal"]["url"] == "http://localhost:7681"


def test_a_user_built_app_previews_from_its_own_projects_venv(tmp_path: Path) -> None:
    # A user-built app is a standalone project the root members do not name, so its
    # preview boots it the way its program does; a built-in keeps the root venv.
    worktree = _write_worktree(tmp_path)
    (worktree / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/apps/chat", "system/apps/system_interface"]\n'
    )
    for package in ("notes", "chat"):
        (worktree / "system" / "apps" / package / "pyproject.toml").write_text(
            f'[project]\nname = "{package}"\n'
        )
    instances = _RecordingInstances(tmp_path)

    assert (
        boot.up(
            "notes",
            worktree,
            tmp_path,
            instances=instances,
            dump_registry=_dump_registry,
        )
        == 0
    )

    spec = instances.up_spec("notes-preview")
    assert spec.command == ["notes"]
    assert spec.project == "system/apps/notes"


def _notes_depending_on(worktree: Path, library: Path) -> None:
    """Make the fixture's notes app a user-built one that depends on ``library`` by absolute path."""
    (worktree / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/apps/chat"]\n'
    )
    (worktree / "system" / "apps" / "notes" / "pyproject.toml").write_text(
        '[project]\nname = "notes"\n\n[tool.uv.sources]\n'
        f'ai-integration = {{ path = "{library}", editable = true }}\n'
    )


def test_a_user_built_app_that_depends_on_a_path_into_its_own_worktree_is_not_booted(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    _notes_depending_on(worktree, worktree / "system" / "libs" / "ai_integration")
    instances = _RecordingInstances(worktree)

    with pytest.raises(
        mod.PreviewError, match=r"write `\.\./\.\./libs/ai_integration`"
    ):
        _up_from_worktree("notes", worktree, instances)

    assert instances.specs == []


def test_a_user_built_app_that_depends_on_a_path_into_the_live_checkout_is_booted(
    tmp_path: Path,
) -> None:
    worktree = _worktree_of_a_live_checkout(tmp_path)
    _notes_depending_on(
        worktree, tmp_path / "live" / "system" / "libs" / "ai_integration"
    )
    instances = _RecordingInstances(worktree)

    assert _up_from_worktree("notes", worktree, instances) == 0
