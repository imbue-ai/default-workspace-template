from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from migrate_workspace_skill import app_ports

_SUPERVISORD_SNIPPET = """
[program:dashboard]
command=python3 system/scripts/oom_tag_service.py user bash -c "python3 system/scripts/forward_port.py --url http://localhost:8091 --name dashboard && uv run dashboard"

[program:cron]
command=cron -f
"""


def test_parse_supervisord_ports_reads_the_forward_port_call() -> None:
    ports = app_ports.parse_supervisord_ports(_SUPERVISORD_SNIPPET)
    assert [(port.name, port.port) for port in ports] == [("dashboard", 8091)]
    assert ports[0].found_in == "supervisord.conf"


# The manifest form the build-app scaffold and every built-in write: no --name,
# the app's name is the program's. Alongside it, a --name call with its flags in
# the other order, and a registration line in a comment that names no port.
_MANIFEST_SUPERVISORD_SNIPPET = """
# The Files app registers its manifest via forward_port.py, then execs dufs.
[program:files]
command=python3 system/services/oom_priority/bin/oom_tag_service.py files bash -c "python3 system/scripts/forward_port.py --manifest system/apps/files/app.toml --url http://localhost:8300 && exec dufs --port 8300"

[program:inbox-status]
command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/forward_port.py --manifest system/apps/inbox_status/app.toml --url http://localhost:8091 && inbox-status"

[program:docs-viewer]
command=bash -c "python3 system/scripts/forward_port.py --name docs-viewer --url http://localhost:8092 --no-icon && jupyter notebook --port 8092"

[eventlistener:oom-tag-backstop]
command=python3 system/services/oom_priority/bin/oom_tag_backstop.py
"""


def test_parse_supervisord_ports_names_a_manifest_registration_after_its_program() -> (
    None
):
    ports = app_ports.parse_supervisord_ports(_MANIFEST_SUPERVISORD_SNIPPET)
    assert [(port.name, port.port) for port in ports] == [
        ("files", 8300),
        ("inbox-status", 8091),
        ("docs-viewer", 8092),
    ]


def test_parse_supervisord_ports_reads_the_real_template_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Read through the scan's own file list rather than a copy of it, so this checks the parser
    # against the config the scan is actually given: the main file plus its drop-ins, which is
    # where every program now lives. A hand-rolled list would keep passing if the scan itself
    # stopped finding the drop-ins. The list is relative to the workspace root, hence the chdir.
    monkeypatch.chdir(Path(__file__).resolve().parents[5])
    ports = [
        port
        for conf in app_ports.local_supervisord_configs(Path())
        for port in app_ports.parse_supervisord_ports(conf.read_text(encoding="utf-8"))
    ]
    # The shell, the chat, the terminal, and Files register from inside their own processes
    # (the registry scan covers them); the others register from their program lines.
    assert ("screen", 8090) in {(port.name, port.port) for port in ports}
    assert not {port.name for port in ports} & {
        "system_interface",
        "terminal",
        "chat",
        "files",
    }
    assert [port.name for port in ports].count("screen") == 1


def _write_dropin_workspace(root: Path) -> Path:
    """A workspace with two drop-ins, a directory named like one, and a decoy directory beside them.

    ``archive.conf/`` is what the listing must skip (it lists regular files only), and
    ``programs.d/`` holds a program no reader of this template is meant to find: the drop-in
    directory is fixed, not read out of the config.
    """
    dropins = root / "system" / "supervisord.conf.d"
    dropins.mkdir(parents=True)
    for program in ("alpha", "beta"):
        (dropins / f"{program}.conf").write_text(
            f"[program:{program}]\ncommand={program}-app\n"
        )
    (dropins / "archive.conf").mkdir()
    (root / "system" / "programs.d").mkdir()
    (root / "system" / "programs.d" / "ghost.conf").write_text(
        "[program:ghost]\ncommand=ghost-app\n"
    )
    conf = root / "system" / "supervisord.conf"
    conf.write_text(
        "[supervisord]\nnodaemon=true\n\n[include]\nfiles = supervisord.conf.d/*.conf\n"
    )
    return conf


def _run_dropin_listing(supervisord_conf: Path) -> list[str]:
    """What the listing shell prints for that config, through a real shell instead of over SSH.

    Run from the filesystem root, which is neither the workspace nor the config's directory: the
    login shell this really runs in is not ours to choose.
    """
    command = app_ports._supervisord_dropin_listing_command(str(supervisord_conf))
    listing = subprocess.run(
        ["bash", "-c", command],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(supervisord_conf.anchor),
        timeout=60,
    ).stdout
    return sorted(line.strip() for line in listing.splitlines() if line.strip())


@pytest.mark.parametrize("directory_name", ["workspace", "with space", "amp&and"])
def test_remote_dropin_listing_names_every_regular_file_in_the_dropin_directory(
    tmp_path: Path, directory_name: str
) -> None:
    """The listing is the source's ``system/supervisord.conf.d/*.conf`` and nothing else.

    The source's path is interpolated into the shell, so one holding a space or an ``&`` has to
    stay one path: splitting it costs the listing every drop-in at once, which is the same empty
    answer a source with none gives, so every real app's port is reported free.
    """
    conf = _write_dropin_workspace(tmp_path / directory_name)

    assert _run_dropin_listing(conf) == [
        str(tmp_path / directory_name / "system/supervisord.conf.d/alpha.conf"),
        str(tmp_path / directory_name / "system/supervisord.conf.d/beta.conf"),
    ]


def test_remote_dropin_listing_is_empty_for_a_source_predating_the_split(
    tmp_path: Path,
) -> None:
    (tmp_path / "system").mkdir()
    conf = tmp_path / "system" / "supervisord.conf"
    conf.write_text(
        "[supervisord]\nnodaemon=true\n\n[program:todo]\ncommand=todo-app\n"
    )

    assert _run_dropin_listing(conf) == []


def test_parse_apps_registry_accepts_both_registry_vintages() -> None:
    current = app_ports.parse_apps_registry(
        '[[apps]]\nname = "dashboard"\nurl = "http://localhost:8091"\n'
    )
    legacy = app_ports.parse_apps_registry(
        '[[applications]]\nname = "dashboard"\nurl = "http://localhost:8091"\n'
    )
    assert [(port.name, port.port) for port in current] == [("dashboard", 8091)]
    assert [(port.name, port.port) for port in legacy] == [("dashboard", 8091)]
    assert "applications" in legacy[0].found_in


def test_parse_apps_registry_reports_a_distinct_instances_url_port_too() -> None:
    ports = app_ports.parse_apps_registry(
        '[[apps]]\nname = "terminal"\nurl = "http://localhost:7681"\n'
        'instances_url = "http://127.0.0.1:7682"\n'
        '[[apps]]\nname = "browser"\nurl = "http://localhost:8081"\n'
        'instances_url = "http://localhost:8081"\n'
    )

    assert [(port.name, port.port, port.found_in) for port in ports] == [
        ("terminal", 7681, "registry [[apps]] url"),
        ("terminal", 7682, "registry [[apps]] instances_url"),
        ("browser", 8081, "registry [[apps]] url"),
    ]


def test_parse_apps_registry_skips_an_entry_with_no_parseable_port() -> None:
    assert (
        app_ports.parse_apps_registry(
            '[[apps]]\nname = "x"\nurl = "unix:///tmp/x.sock"\n'
        )
        == []
    )


def test_reconcile_ports_never_auto_resolves_a_real_wiring_collision() -> None:
    source = [
        app_ports.AppPort(
            "dashboard", 8091, "http://localhost:8091", "supervisord.conf"
        ),
        app_ports.AppPort("triage", 8092, "http://localhost:8092", "supervisord.conf"),
        app_ports.AppPort("news", 8093, "http://localhost:8093", "supervisord.conf"),
    ]
    local = [
        app_ports.AppPort(
            "dashboard", 9000, "http://localhost:9000", "supervisord.conf"
        ),
        app_ports.AppPort("weather", 8092, "http://localhost:8092", "supervisord.conf"),
    ]
    result = app_ports.reconcile_ports(source, local)
    assert [entry["name"] for entry in result["name_collisions"]] == ["dashboard"]
    assert [entry["name"] for entry in result["port_collisions"]] == ["triage"]
    assert [entry["name"] for entry in result["free"]] == ["news"]
    collides_with = result["port_collisions"][0]["collides_with"]
    assert isinstance(collides_with, dict)
    assert collides_with["name"] == "weather"
