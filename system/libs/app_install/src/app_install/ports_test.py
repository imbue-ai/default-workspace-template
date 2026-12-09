from pathlib import Path

import pytest

from app_install.errors import PortUnavailableError
from app_install.ports import allocate_named_ports
from app_install.ports import allocate_port
from app_install.ports import ports_in_use
from app_install.testing import never_bound
from app_install.testing import write_workspace_file
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.testing import write_app_manifest

# An app the workspace ships, which holds two ports no program line registers.
_BUILT_IN_WITH_FIXED_PORTS = """\
name = "screen"
display_name = "Screen"
internal = true

[[ports]]
name = "cdp"
number = 8083

[[ports]]
name = "neko"
number = 8091
"""


def _record(name: str, port: int) -> AppRecord:
    return AppRecord(name=name, package=name, port=port, origin=AppOrigin.LOCAL)


def test_an_empty_workspace_gets_the_first_automatic_port(tmp_path: Path) -> None:
    assert allocate_port(tmp_path, (), None, never_bound) == 8080


def test_a_port_held_by_a_program_a_registry_row_or_a_record_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    write_workspace_file(
        tmp_path,
        "system/supervisord.conf.d/digest.conf",
        '[program:digest]\ncommand=bash -c "forward_port.py --manifest x --url http://localhost:8080 && exec digest"\n',
    )
    write_workspace_file(
        tmp_path, "data/.state/apps.toml", '[[apps]]\nname = "notes"\nurl = "http://127.0.0.1:8081"\n'
    )
    records = (_record("inbox", 8082),)

    assert ports_in_use(tmp_path, records) >= {8080, 8081, 8082}
    assert allocate_port(tmp_path, records, None, never_bound) == 8083


def test_a_port_an_app_without_a_record_fixes_in_its_manifest_is_never_given_out(tmp_path: Path) -> None:
    write_app_manifest(tmp_path, "screen", _BUILT_IN_WITH_FIXED_PORTS, is_icon_written=False)
    records = tuple(
        _record(f"app{port}", port) for port in (8080, 8081, 8082, 8084, 8085, 8086, 8087, 8088, 8089, 8090)
    )

    assert ports_in_use(tmp_path, records) >= {8083, 8091}
    assert allocate_port(tmp_path, records, None, never_bound) == 8092


def test_a_number_in_the_manifest_of_an_app_with_a_record_holds_no_port(tmp_path: Path) -> None:
    write_app_manifest(tmp_path, "screen", _BUILT_IN_WITH_FIXED_PORTS, is_icon_written=False)
    records = (AppRecord(name="screen", package="screen", port=8080, origin=AppOrigin.LOCAL),)

    assert ports_in_use(tmp_path, records) == {8080}


def test_a_manifest_that_cannot_be_read_fixes_no_port(tmp_path: Path) -> None:
    write_app_manifest(tmp_path, "broken", "name = [\n", is_icon_written=False)

    assert allocate_port(tmp_path, (), None, never_bound) == 8080


def test_every_port_a_record_holds_is_in_use(tmp_path: Path) -> None:
    records = (AppRecord(name="notes", package="notes", port=8080, ports={"stream": 8081}, origin=AppOrigin.LOCAL),)

    assert ports_in_use(tmp_path, records) == {8080, 8081}
    assert allocate_port(tmp_path, records, None, never_bound) == 8082


def test_each_declared_port_keeps_its_number_or_gets_the_lowest_free_one(tmp_path: Path) -> None:
    records = (_record("inbox", 8081),)

    ports = allocate_named_ports(
        tmp_path, records, ["stream", "worker", "metrics"], {"worker": 8080, "gone": 8095}, {8082}, never_bound
    )

    # 8080 is kept without a probe, 8081 is another app's, and 8082 is the app's own main port.
    assert ports == {"worker": 8080, "stream": 8083, "metrics": 8084}


def test_a_newly_declared_port_skips_a_port_something_is_bound_to_and_a_kept_one_is_not_probed(
    tmp_path: Path,
) -> None:
    probed: list[int] = []

    def is_bound(port: int) -> bool:
        probed.append(port)
        return port == 8081

    ports = allocate_named_ports(tmp_path, (), ["stream", "worker"], {"stream": 8080}, set(), is_bound)

    assert ports == {"stream": 8080, "worker": 8082}
    assert 8080 not in probed


def test_a_port_something_is_bound_to_right_now_is_skipped(tmp_path: Path) -> None:
    assert allocate_port(tmp_path, (), None, lambda port: port in (8080, 8081)) == 8082


def test_a_requested_port_that_is_free_is_the_one_given(tmp_path: Path) -> None:
    assert allocate_port(tmp_path, (_record("inbox", 8080),), 8093, never_bound) == 8093


@pytest.mark.parametrize("requested_port", [8080, 8083, 8095])
def test_a_requested_port_that_is_taken_is_refused(tmp_path: Path, requested_port: int) -> None:
    write_app_manifest(tmp_path, "screen", _BUILT_IN_WITH_FIXED_PORTS, is_icon_written=False)
    records = (_record("inbox", 8080),)

    with pytest.raises(PortUnavailableError, match=str(requested_port)):
        allocate_port(tmp_path, records, requested_port, lambda port: port == 8095)


def test_a_registry_that_does_not_parse_names_no_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    write_workspace_file(tmp_path, "data/.state/apps.toml", "[[apps\n")

    assert allocate_port(tmp_path, (), None, never_bound) == 8080


@pytest.mark.parametrize("requested_port", [-1, 0, 65536, 70000])
def test_a_requested_number_that_is_no_port_is_refused_before_it_is_probed(
    tmp_path: Path, requested_port: int
) -> None:
    probed: list[int] = []

    with pytest.raises(PortUnavailableError, match="is not a port"):
        allocate_port(tmp_path, (), requested_port, lambda port: bool(probed.append(port)))

    assert probed == []
