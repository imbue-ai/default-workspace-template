"""Which loopback port a user app's main program gets, and each further port its manifest declares.

A port is the lowest one at or above 8080 that nothing in the workspace holds: no supervisord
program registers on it, no registry row names it, no app record has it, no app without a record
declares it as a fixed port in its manifest, and nothing is bound to it right now.
"""

import re
import socket
import tomllib
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Final

from loguru import logger

from app_install.derived import is_generated_for
from app_install.derived import program_names
from app_install.errors import PortUnavailableError
from app_install.paths import APPS_DIRECTORY
from app_install.paths import MANIFEST_FILENAME
from app_install.paths import manifest_path
from app_install.paths import supervisord_conf_files
from app_manifest.errors import AppManifestError
from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from app_manifest.records import HIGHEST_PORT
from app_manifest.records import LOWEST_PORT
from app_manifest.records import AppRecord
from app_manifest.records import load_all_records
from app_manifest.registry_location import registry_path

LOWEST_AUTOMATIC_PORT: Final[int] = 8080
_LOCALHOST_PORT_PATTERN: Final[re.Pattern[str]] = re.compile(r"http://(?:localhost|127\.0\.0\.1):(\d+)")
# The loopback URL one ``forward_port.py`` call of a program line is given. Narrower than the pattern above: a
# program that only names a URL, as one that calls another app does, registers nothing on its port.
_REGISTERED_PORT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""forward_port\.py\b[^&|;\n]*?--url(?:\s+|=)[\\"']*http://(?:localhost|127\.0\.0\.1):(\d+)"""
)


def is_port_bound(port: int) -> bool:
    """Whether something is listening on ``port`` on loopback right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _supervisord_ports(repo_root: Path) -> set[int]:
    """Every port a program registers on: each registers its backend through a ``forward_port.py`` call naming
    ``http://localhost:<port>``."""
    ports: set[int] = set()
    for path in supervisord_conf_files(repo_root):
        ports.update(int(match.group(1)) for match in _LOCALHOST_PORT_PATTERN.finditer(path.read_text()))
    return ports


def read_registry_rows(repo_root: Path) -> tuple[dict[str, object], ...]:
    """Every row of the app registry; none when the workspace has no registry or it does not parse."""
    path = registry_path()
    registry = path if path.is_absolute() else repo_root / path
    if not registry.is_file():
        return ()
    try:
        rows = tomllib.loads(registry.read_text(encoding="utf-8")).get("apps", [])
    except tomllib.TOMLDecodeError as e:
        # The registry is machine state the shell rebuilds; an unreadable one names nothing.
        logger.debug("Reading no rows from the registry {}, which does not parse: {}", registry, e)
        return ()
    return tuple(row for row in rows if isinstance(row, dict))


def local_port_of_row(row: Mapping[str, object]) -> int | None:
    """The loopback port a registry row's URL names; None for a row that names none."""
    match = _LOCALHOST_PORT_PATTERN.search(str(row.get("url", "")))
    return int(match.group(1)) if match is not None else None


def _registry_ports(repo_root: Path) -> set[int]:
    ports = (local_port_of_row(row) for row in read_registry_rows(repo_root))
    return {port for port in ports if port is not None}


def fixed_port_holders(repo_root: Path, records: Sequence[AppRecord]) -> dict[int, list[str]]:
    """Every port an app without a record declares with a number in its manifest, with what holds it: one the
    app holds although no program line registers it and nothing may be bound to it now (a program that is
    usually stopped)."""
    apps_directory = repo_root / APPS_DIRECTORY
    if not apps_directory.is_dir():
        return {}
    recorded_packages = {record.package for record in records}
    holders_by_port: dict[int, list[str]] = {}
    for directory in sorted(apps_directory.iterdir()):
        path = directory / MANIFEST_FILENAME
        if directory.name in recorded_packages or not path.is_file():
            continue
        try:
            manifest = load_manifest(path, repo_root=repo_root, mode=ManifestReadMode.TOLERANT)
        except AppManifestError as e:
            # A warning: the ports this app fixes, if it fixes any, are now given out like any other.
            logger.warning("Reading no fixed ports from {}, which cannot be read: {}", path, e)
            continue
        for port in manifest.ports:
            if port.number is not None:
                holders_by_port.setdefault(port.number, []).append(
                    f"{manifest.name} (its {port.name} port, fixed in its manifest)"
                )
    return holders_by_port


def _own_program_names(repo_root: Path, record: AppRecord) -> frozenset[str]:
    """What the recorded app's programs are named: the app's name, which its main program has unless its
    manifest names another, and every program its manifest calls for when the manifest can be read."""
    names = frozenset({str(record.name)})
    path = manifest_path(repo_root, record.package)
    if not path.is_file():
        return names
    try:
        manifest = load_manifest(path, repo_root=repo_root, mode=ManifestReadMode.TOLERANT)
    except AppManifestError as e:
        logger.debug("Reading no program names from {}, which cannot be read: {}", path, e)
        return names
    return names | frozenset(program_names(manifest))


def _is_program_file_of(path: Path, record: AppRecord, own_program_names: AbstractSet[str]) -> bool:
    """Whether the program file at ``path`` is the recorded app's own: one the generator wrote for it, or one
    named as its programs are (``own_program_names``, or ``<name>-<role>``), which holds for a file edited by
    hand since."""
    return (
        is_generated_for(path, record.package)
        or path.stem in own_program_names
        or path.stem.startswith(f"{record.name}-")
    )


def unrecorded_port_holders(repo_root: Path, records: Sequence[AppRecord]) -> dict[int, list[str]]:
    """Every port held by something that has no record, with what holds it: a port an app without a record
    fixes in its manifest, and a port a program file registers that is no recorded app's own (a built-in app's,
    a service's, an app from before records). A record that comes to hold one of these shares its port with
    something `regenerate` cannot move.

    Only a ``forward_port.py`` call registers a port. A file that names a port's URL some other way holds
    nothing here, though the allocator steps over that port: a record is moved off a port only for something
    that serves on it."""
    holders_by_port = fixed_port_holders(repo_root, records)
    records_and_program_names = [(record, _own_program_names(repo_root, record)) for record in records]
    for path in supervisord_conf_files(repo_root):
        if any(_is_program_file_of(path, record, names) for record, names in records_and_program_names):
            continue
        relative_path = path.relative_to(repo_root).as_posix()
        for port in sorted({int(match.group(1)) for match in _REGISTERED_PORT_PATTERN.finditer(path.read_text())}):
            holders_by_port.setdefault(port, []).append(f"{relative_path} (registered by its program)")
    return holders_by_port


def ports_in_use(repo_root: Path, records: Sequence[AppRecord]) -> set[int]:
    """Every port the workspace's files say is taken."""
    return (
        _supervisord_ports(repo_root)
        | _registry_ports(repo_root)
        | {record.port for record in records}
        | {number for record in records for number in record.ports.values()}
        | set(fixed_port_holders(repo_root, records))
    )


def records_holding_ports(repo_root: Path, worktree: Path) -> tuple[AppRecord, ...]:
    """Every record whose ports are taken while an app is registered in ``worktree``, a worktree of the checkout
    at ``repo_root``: the worktree's, which hold the app being registered, and the checkout's own, which may hold
    one that is not committed yet or was committed after the worktree was made. A port no browser reaches is
    named nowhere but in its app's record, so no scan of the checkout's other files makes up for a record left
    out."""
    return (*load_all_records(repo_root), *load_all_records(worktree))


def _lowest_free_port(taken: AbstractSet[int], is_bound: Callable[[int], bool]) -> int:
    for port in range(LOWEST_AUTOMATIC_PORT, HIGHEST_PORT + 1):
        if port not in taken and not is_bound(port):
            return port
    raise PortUnavailableError(f"no free port at or above {LOWEST_AUTOMATIC_PORT}")


def allocate_port(
    repo_root: Path,
    records: Sequence[AppRecord],
    requested_port: int | None,
    is_bound: Callable[[int], bool],
) -> int:
    """``requested_port`` when it is free, else the lowest free port; raises PortUnavailableError for a requested
    port that is taken or is no port at all."""
    taken = ports_in_use(repo_root, records)
    if requested_port is not None:
        if not LOWEST_PORT <= requested_port <= HIGHEST_PORT:
            raise PortUnavailableError(
                f"{requested_port} is not a port: a port is a number from {LOWEST_PORT} to {HIGHEST_PORT}"
            )
        if requested_port in taken or is_bound(requested_port):
            raise PortUnavailableError(f"port {requested_port} is already in use by another app or service")
        return requested_port
    return _lowest_free_port(taken, is_bound)


def allocate_named_ports(
    repo_root: Path,
    records: Sequence[AppRecord],
    names: Sequence[str],
    kept_port_by_name: Mapping[str, int],
    own_ports: AbstractSet[int],
    is_bound: Callable[[int], bool],
) -> dict[str, int]:
    """A port for each of the ``names`` an app's manifest declares: the one ``kept_port_by_name`` already has
    for the name, and otherwise the lowest free one. ``own_ports`` are ports of the app that ``records`` do not
    hold yet (its main port, while it is being registered). A kept port is not probed: the app itself may be
    listening on it. Raises PortUnavailableError when no port is free."""
    port_by_name = {name: kept_port_by_name[name] for name in names if name in kept_port_by_name}
    taken = ports_in_use(repo_root, records) | set(own_ports) | set(port_by_name.values())
    for name in names:
        if name not in port_by_name:
            port_by_name[name] = _lowest_free_port(taken, is_bound)
            taken.add(port_by_name[name])
    return port_by_name
