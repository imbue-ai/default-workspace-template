"""Show the workspace's timezone beside the computer's, or set it the way Imbue Studio does.

Schedules run in the container's local time. The bootstrap applies ``data/.state/user_timezone``
at each boot; the client that created the workspace wrote it, a computer's Imbue Studio may switch it
to that computer's zone, and the user can change it in Imbue Studio (Workspace settings > Timezone),
which also writes ``data/.state/user_timezone_source`` (``user``) to record that the user chose it.

``show`` prints the container's zone (``/etc/timezone``), the recorded zone and whether the user
chose it, the computer's zone (``GET /minds-api-proxy/api/v1/timezone`` through the latchkey
gateway, which needs no grant), and one verdict line comparing the container's zone with the
computer's.

``set <Area/City>`` checks the zone against this container's zoneinfo database, then asks Imbue
Studio to set it (``PATCH /minds-api-proxy/api/v1/workspaces/<id>``, addressed by the primary
agent's id, which needs the ``minds-workspaces-update`` grant on that id). Studio checks the zone,
applies it inside the workspace and records it as the user's choice. Only when Studio cannot be
reached, or answers without applying it, does the script apply the zone itself, with the writes
Studio's own program makes: the container first (``/etc/localtime``, then ``/etc/timezone``), then
the two state files, so a failed container write leaves the recorded zone as it was.

Usage:
    uv run --no-sync .agents/skills/manage-routines/python/manage_routines_skill/workspace_timezone.py show
    uv run --no-sync .agents/skills/manage-routines/python/manage_routines_skill/workspace_timezone.py set <Area/City>

Exit codes:
    0  ``show`` printed the zones; ``set`` applied the zone ("by Imbue Studio" or "locally").
    1  Imbue Studio refused the change, or the workspace's id could not be found; the reason is
       printed. Nothing was changed.
    2  A usage error, or a zone this workspace does not know.
    3  The ``minds-workspaces-update`` grant on the printed workspace id is needed first.
    4  Applying the zone locally failed (for example, not root); what was and was not changed is
       printed.

Environment:
    LATCHKEY_GATEWAY, LATCHKEY_GATEWAY_PASSWORD, LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE
        The gateway mngr injects into the agent's environment, read and sent as
        ``system/libs/latchkey_access`` spells them. The script uses the standard library rather
        than that package, which loads pydantic, so a run does not pay for it at startup.
    MNGR_AGENT_ID
        This agent's id, the workspace id when no primary agent is listed.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum, auto
from pathlib import Path
from typing import Final, assert_never
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# The workspace's main checkout, where the bootstrap and Studio's program read the state files. Not
# this module's own checkout: a worker runs the script from a worktree of its own, without ``data/``.
_WORKSPACE_ROOT: Final[Path] = Path("/home/user/workspace")

ENV_AGENT_ID: Final[str] = "MNGR_AGENT_ID"
ENV_GATEWAY: Final[str] = "LATCHKEY_GATEWAY"
ENV_GATEWAY_PASSWORD: Final[str] = "LATCHKEY_GATEWAY_PASSWORD"
ENV_GATEWAY_PERMISSIONS_OVERRIDE: Final[str] = "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"
HEADER_GATEWAY_PASSWORD: Final[str] = "X-Latchkey-Gateway-Password"
HEADER_GATEWAY_PERMISSIONS_OVERRIDE: Final[str] = (
    "X-Latchkey-Gateway-Permissions-Override"
)
USER_TIMEZONE_SOURCE_CHOSEN_BY_USER: Final[str] = "user"
UPDATE_PERMISSION: Final[str] = "minds-workspaces-update"

_COMPUTER_TIMEZONE_PATH: Final[str] = "/minds-api-proxy/api/v1/timezone"
_WORKSPACE_PATH: Final[str] = "/minds-api-proxy/api/v1/workspaces/{workspace_id}"

_COMPUTER_TIMEZONE_TIMEOUT_SECONDS: Final[float] = 10.0
# Studio applies the zone by running a program inside this workspace, which takes an exec round trip.
_SET_TIMEOUT_SECONDS: Final[float] = 120.0
# ``mngr ls`` is an interpreter start plus provider discovery, slow on a host short of memory.
_PRIMARY_LOOKUP_TIMEOUT_SECONDS: Final[float] = 30.0

_WRITTEN_FILE_MODE: Final[int] = 0o644

# The instants two zones are compared at, as Imbue Studio compares them: now, and daily for a year.
_EQUIVALENCE_SAMPLE_COUNT: Final[int] = 367
_EQUIVALENCE_SAMPLE_SPACING: Final[timedelta] = timedelta(days=1)

EXIT_OK: Final[int] = 0
EXIT_REFUSED: Final[int] = 1
EXIT_USAGE: Final[int] = 2
EXIT_NEEDS_GRANT: Final[int] = 3
EXIT_APPLY_FAILED: Final[int] = 4


class WorkspaceTimezoneError(Exception):
    """The workspace's timezone could not be read or set."""


class TimezoneApplyError(WorkspaceTimezoneError, OSError):
    """Applying a zone to this container failed."""


class GatewayUnreachableError(WorkspaceTimezoneError, OSError):
    """The latchkey gateway did not answer, or answered with something that is not HTTP."""


@dataclass(frozen=True)
class HttpAnswer:
    status: int
    text: str

    def json_object(self) -> dict[str, object]:
        """The answer's JSON object; empty when it is not one."""
        try:
            body = json.loads(self.text)
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def error_message(self) -> str:
        error = self.json_object().get("error")
        if isinstance(error, str) and error:
            return error
        return self.text.strip()[:200] or "(no message)"


@dataclass(frozen=True)
class Gateway:
    """The latchkey gateway the environment names, and the headers every request to it carries."""

    base_url: str
    password: str = field(repr=False)
    permissions_override: str = field(repr=False)

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> Gateway | None:
        """The gateway ``environ`` names, or None when the address or the password is missing."""
        base_url = environ.get(ENV_GATEWAY, "")
        password = environ.get(ENV_GATEWAY_PASSWORD, "")
        if not base_url or not password:
            return None
        return cls(
            base_url=base_url.rstrip("/"),
            password=password,
            permissions_override=environ.get(ENV_GATEWAY_PERMISSIONS_OVERRIDE, ""),
        )

    def request(
        self, method: str, path: str, body: dict[str, object] | None, timeout: float
    ) -> HttpAnswer:
        """Send one request; raises GatewayUnreachableError when no HTTP answer comes back."""
        headers = {HEADER_GATEWAY_PASSWORD: self.password}
        # A desktop-hosted gateway needs the override JWT; a VPS-hosted one never injects it.
        if self.permissions_override:
            headers[HEADER_GATEWAY_PERMISSIONS_OVERRIDE] = self.permissions_override
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            status, raw_body = self._send(request, timeout)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise GatewayUnreachableError(f"{type(exc).__name__}: {exc}") from exc
        return HttpAnswer(status, raw_body.decode("utf-8", "replace"))

    @staticmethod
    def _send(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
        """The status and body of any HTTP answer; a transport failure, even mid-body, raises."""
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return int(exc.code), exc.read()


@dataclass(frozen=True)
class TimezonePaths:
    """Every file a show reads and a local apply writes."""

    localtime: Path
    timezone_name: Path
    zoneinfo_dir: Path
    user_timezone: Path
    user_timezone_source: Path

    @classmethod
    def of_workspace(cls, workspace_root: Path) -> TimezonePaths:
        return cls(
            localtime=Path("/etc/localtime"),
            timezone_name=Path("/etc/timezone"),
            zoneinfo_dir=Path("/usr/share/zoneinfo"),
            user_timezone=workspace_root / "data" / ".state" / "user_timezone",
            user_timezone_source=workspace_root
            / "data"
            / ".state"
            / "user_timezone_source",
        )


class PrimaryAgentFinderInterface(ABC):
    """Finds the workspace's primary agent, whose id Imbue Studio addresses the workspace by."""

    @abstractmethod
    def find_primary_agent_id(self) -> str | None:
        """The primary agent's id, or None when none is listed."""


class MngrPrimaryAgentFinder(PrimaryAgentFinderInterface):
    """Asks ``mngr ls`` for the agent carrying the ``is_primary`` label."""

    def find_primary_agent_id(self) -> str | None:
        try:
            completed = subprocess.run(
                ["mngr", "ls", "--include", "has(labels.is_primary)", "--ids"],
                capture_output=True,
                text=True,
                timeout=_PRIMARY_LOOKUP_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            sys.stderr.write(
                f"workspace_timezone: could not list the primary agent ({exc})\n"
            )
            return None
        # Read stdout whatever the exit code: ``mngr ls`` exits non-zero when any provider errored,
        # after printing every agent it did list.
        for line in completed.stdout.splitlines():
            if line.strip():
                return line.strip()
        if completed.returncode != 0:
            error_lines = completed.stderr.strip().splitlines()
            sys.stderr.write(
                f"workspace_timezone: could not list the primary agent (mngr ls exited "
                f"{completed.returncode}: {error_lines[-1] if error_lines else 'no output'})\n"
            )
        return None


def _read_stripped_text(path: Path) -> str:
    """A small file's stripped text; empty when it is absent or cannot be read."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def is_known_zone_name(zone_name: str, zoneinfo_dir: Path) -> bool:
    """Whether ``zone_name`` is a zone this container's zoneinfo database can apply."""
    try:
        ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        # OSError: a database area such as ``Europe`` names a directory, not a zone.
        return False
    return (zoneinfo_dir / zone_name).is_file()


def _zone_or_none(zone_name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def are_timezones_equivalent(
    first_zone_name: str, second_zone_name: str, now: datetime
) -> bool:
    """Whether two zones keep the same clock time, now and through the coming year.

    Two names for one place (``Asia/Kolkata`` and ``Asia/Calcutta``), or two places that share their
    rules, are equivalent. A name the database does not know is equivalent only to itself.
    """
    if first_zone_name == second_zone_name:
        return True
    first_zone = _zone_or_none(first_zone_name)
    second_zone = _zone_or_none(second_zone_name)
    if first_zone is None or second_zone is None:
        return False
    for sample_idx in range(_EQUIVALENCE_SAMPLE_COUNT):
        instant = now + sample_idx * _EQUIVALENCE_SAMPLE_SPACING
        if (
            instant.astimezone(first_zone).utcoffset()
            != instant.astimezone(second_zone).utcoffset()
        ):
            return False
    return True


class ZoneComparison(StrEnum):
    SAME = auto()
    DIFFERENT = auto()
    COMPUTER_UNKNOWN = auto()
    WORKSPACE_UNKNOWN = auto()


@dataclass(frozen=True)
class TimezoneFacts:
    container_timezone: str
    recorded_timezone: str
    is_chosen_by_user: bool
    computer_timezone: str
    computer_timezone_error: str

    @property
    def comparison(self) -> ZoneComparison:
        if not self.container_timezone:
            return ZoneComparison.WORKSPACE_UNKNOWN
        if not self.computer_timezone:
            return ZoneComparison.COMPUTER_UNKNOWN
        if are_timezones_equivalent(
            self.container_timezone, self.computer_timezone, datetime.now(UTC)
        ):
            return ZoneComparison.SAME
        return ZoneComparison.DIFFERENT


def read_computer_timezone(gateway: Gateway | None) -> tuple[str, str]:
    """``(zone, "")`` for the computer running Imbue Studio, or ``("", reason)`` when it is unknown."""
    if gateway is None:
        return "", "the latchkey gateway environment is not set"
    try:
        answer = gateway.request(
            "GET", _COMPUTER_TIMEZONE_PATH, None, _COMPUTER_TIMEZONE_TIMEOUT_SECONDS
        )
    except GatewayUnreachableError as exc:
        return "", f"Imbue Studio could not be reached: {exc}"
    if answer.status != 200:
        return "", f"Imbue Studio answered {answer.status}: {answer.error_message()}"
    body = answer.json_object()
    if not body:
        return "", "Imbue Studio's answer is not a JSON object"
    zone = body.get("timezone")
    if not isinstance(zone, str) or not zone:
        return "", "Imbue Studio could not determine the computer's timezone"
    return zone, ""


def read_timezone_facts(paths: TimezonePaths, gateway: Gateway | None) -> TimezoneFacts:
    computer_timezone, computer_timezone_error = read_computer_timezone(gateway)
    return TimezoneFacts(
        container_timezone=_read_stripped_text(paths.timezone_name),
        recorded_timezone=_read_stripped_text(paths.user_timezone),
        is_chosen_by_user=_read_stripped_text(paths.user_timezone_source)
        == USER_TIMEZONE_SOURCE_CHOSEN_BY_USER,
        computer_timezone=computer_timezone,
        computer_timezone_error=computer_timezone_error,
    )


def describe_timezone_facts(facts: TimezoneFacts) -> str:
    if not facts.recorded_timezone:
        recorded = "none recorded"
    elif facts.is_chosen_by_user:
        recorded = f"{facts.recorded_timezone} (chosen by the user)"
    else:
        recorded = f"{facts.recorded_timezone} (inherited from a computer, not chosen by the user)"
    if (
        facts.recorded_timezone
        and facts.container_timezone
        and facts.recorded_timezone != facts.container_timezone
    ):
        recorded += "; the workspace switches to it at its next boot"
    computer = facts.computer_timezone or f"unknown ({facts.computer_timezone_error})"
    match facts.comparison:
        case ZoneComparison.SAME:
            verdict = "Same: the workspace runs in the computer's timezone."
        case ZoneComparison.DIFFERENT:
            verdict = f"Differ: routines run in {facts.container_timezone}, not in the computer's {facts.computer_timezone}."
        case ZoneComparison.COMPUTER_UNKNOWN:
            verdict = "Computer's zone unknown: routines run in the workspace's zone."
        case ZoneComparison.WORKSPACE_UNKNOWN:
            verdict = "Workspace's zone unknown: /etc/timezone is missing or empty."
        case _ as unreachable:
            assert_never(unreachable)
    return "\n".join(
        (
            f"Workspace (container) zone: {facts.container_timezone or 'unknown'}",
            f"Recorded zone: {recorded}",
            f"Computer's zone: {computer}",
            f"Verdict: {verdict}",
        )
    )


class StudioOutcome(StrEnum):
    APPLIED = auto()
    NOT_APPLIED = auto()
    UNREACHABLE = auto()
    NEEDS_GRANT = auto()
    REFUSED = auto()


@dataclass(frozen=True)
class StudioAnswer:
    outcome: StudioOutcome
    detail: str


def ask_studio_to_set_timezone(
    gateway: Gateway, workspace_id: str, zone_name: str
) -> StudioAnswer:
    """Ask Imbue Studio to set the workspace's zone, and say what came of it."""
    try:
        answer = gateway.request(
            "PATCH",
            _WORKSPACE_PATH.format(workspace_id=workspace_id),
            {"timezone": zone_name},
            _SET_TIMEOUT_SECONDS,
        )
    except GatewayUnreachableError as exc:
        return StudioAnswer(StudioOutcome.UNREACHABLE, str(exc))
    status = answer.status
    if 200 <= status < 300:
        if "timezone" in answer.json_object():
            return StudioAnswer(StudioOutcome.APPLIED, "")
        # CLEANUP: drop this branch once every supported Imbue Studio release handles the
        # ``timezone`` field of PATCH /api/v1/workspaces/<id>; an older one ignores it.
        return StudioAnswer(
            StudioOutcome.NOT_APPLIED,
            "this version of Imbue Studio does not set timezones",
        )
    if status == 403:
        return StudioAnswer(StudioOutcome.NEEDS_GRANT, answer.error_message())
    if status == 409 or status >= 500:
        # The gateway's proxy answers 502 or 503 when it cannot reach Studio; Studio answers 409
        # when it could not reach this workspace, and 502 when its program in the workspace failed
        # to apply the zone or did not confirm it. Applying it here again is harmless: the writes
        # are the same.
        return StudioAnswer(
            StudioOutcome.UNREACHABLE, f"{status}: {answer.error_message()}"
        )
    return StudioAnswer(StudioOutcome.REFUSED, f"{status}: {answer.error_message()}")


@contextmanager
def _removed_on_failure(scratch_path: Path) -> Generator[None]:
    """Remove ``scratch_path`` when the block fails: its name is unique, so no later run would."""
    try:
        yield
    except OSError:
        scratch_path.unlink(missing_ok=True)
        raise


def _write_text_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, scratch = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    with _removed_on_failure(Path(scratch)):
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            # mkstemp makes the scratch owner-only; /etc/timezone and the state files are world-readable.
            os.fchmod(out.fileno(), _WRITTEN_FILE_MODE)
            out.write(text)
        os.replace(scratch, path)


def _point_localtime_at_zone(zone_file: Path, localtime_path: Path) -> None:
    """Swap the localtime link in one rename, so no reader ever finds it missing."""
    scratch_link = localtime_path.with_name(
        f"{localtime_path.name}.minds-tmp-{os.getpid()}"
    )
    scratch_link.unlink(missing_ok=True)
    os.symlink(zone_file, scratch_link)
    with _removed_on_failure(scratch_link):
        os.replace(scratch_link, localtime_path)


def apply_timezone_locally(zone_name: str, paths: TimezonePaths) -> None:
    """Apply ``zone_name`` to the container, then record it as the user's choice.

    Raises TimezoneApplyError, whose message says how far the apply got. The container is changed
    first, so when that fails the state files stay as they were and the next boot does not switch
    to a zone the user was told failed.
    """
    try:
        _point_localtime_at_zone(paths.zoneinfo_dir / zone_name, paths.localtime)
    except OSError as exc:
        raise TimezoneApplyError(
            f"could not apply {zone_name!r} to the container: {exc}. Nothing was changed."
        ) from exc
    try:
        _write_text_atomically(paths.timezone_name, zone_name + "\n")
    except OSError as exc:
        raise TimezoneApplyError(
            f"pointed {paths.localtime} at {zone_name!r}, but could not write {paths.timezone_name}: {exc}. "
            "The recorded zone was not changed."
        ) from exc
    try:
        _write_text_atomically(paths.user_timezone, zone_name + "\n")
        _write_text_atomically(
            paths.user_timezone_source, USER_TIMEZONE_SOURCE_CHOSEN_BY_USER + "\n"
        )
    except OSError as exc:
        raise TimezoneApplyError(
            f"applied {zone_name!r} to the container, but could not record it as the user's choice: {exc}"
        ) from exc


def set_timezone(
    zone_name: str,
    *,
    paths: TimezonePaths,
    gateway: Gateway | None,
    primary_agent_finder: PrimaryAgentFinderInterface,
    environ: Mapping[str, str],
) -> int:
    """Set the workspace's zone through Imbue Studio, or locally when Studio cannot; return the exit code."""
    if not is_known_zone_name(zone_name, paths.zoneinfo_dir):
        print(
            f"{zone_name!r} is not a timezone this workspace knows (expected an Area/City name).",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if gateway is None:
        primary_agent_id = None
        workspace_id = ""
        answer = StudioAnswer(
            StudioOutcome.UNREACHABLE, "the latchkey gateway environment is not set"
        )
    else:
        primary_agent_id = primary_agent_finder.find_primary_agent_id()
        workspace_id = primary_agent_id or environ.get(ENV_AGENT_ID, "")
        if not workspace_id:
            print(
                f"Could not find this workspace's id: no primary agent is listed and {ENV_AGENT_ID} is not set.",
                file=sys.stderr,
            )
            return EXIT_REFUSED
        answer = ask_studio_to_set_timezone(gateway, workspace_id, zone_name)
    match answer.outcome:
        case StudioOutcome.APPLIED:
            print(f"Set the workspace's timezone to {zone_name} by Imbue Studio.")
            return EXIT_OK
        case StudioOutcome.NEEDS_GRANT:
            return _report_grant_needed(
                workspace_id,
                is_primary_agent_id=bool(primary_agent_id),
                studio_detail=answer.detail,
            )
        case StudioOutcome.REFUSED:
            print(
                f"Imbue Studio refused to set the timezone to {zone_name}: {answer.detail}",
                file=sys.stderr,
            )
            return EXIT_REFUSED
        case StudioOutcome.NOT_APPLIED | StudioOutcome.UNREACHABLE:
            return _apply_locally_after_studio_declined(
                zone_name, paths, studio_detail=answer.detail
            )
        case _ as unreachable:
            assert_never(unreachable)


def _report_grant_needed(
    workspace_id: str, *, is_primary_agent_id: bool, studio_detail: str
) -> int:
    whose = (
        "the primary agent's id"
        if is_primary_agent_id
        else "this agent's own id: no primary agent was found"
    )
    print(
        f"Imbue Studio needs the {UPDATE_PERMISSION} permission on workspace {workspace_id} ({whose}). "
        f"It answered: {studio_detail}",
        file=sys.stderr,
    )
    return EXIT_NEEDS_GRANT


def _apply_locally_after_studio_declined(
    zone_name: str, paths: TimezonePaths, *, studio_detail: str
) -> int:
    try:
        apply_timezone_locally(zone_name, paths)
    except TimezoneApplyError as exc:
        print(
            f"Imbue Studio did not set the timezone ({studio_detail}), and applying it locally failed: {exc}",
            file=sys.stderr,
        )
        return EXIT_APPLY_FAILED
    print(
        f"Set the workspace's timezone to {zone_name} locally (Imbue Studio did not: {studio_detail})."
    )
    return EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    paths: TimezonePaths | None = None,
    primary_agent_finder: PrimaryAgentFinderInterface | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Show the workspace's timezone beside the computer's, or set it through Imbue Studio."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "show",
        help="Print the container's, the recorded and the computer's zones, and a verdict.",
    )
    set_parser = subparsers.add_parser(
        "set", help="Set the workspace's zone, as the user's choice."
    )
    set_parser.add_argument(
        "zone", metavar="Area/City", help="An IANA zone name, e.g. America/Los_Angeles."
    )
    args = parser.parse_args(argv)

    resolved_paths = paths or TimezonePaths.of_workspace(_WORKSPACE_ROOT)
    resolved_environ = os.environ if environ is None else environ
    gateway = Gateway.from_environ(resolved_environ)
    match args.command:
        case "show":
            print(describe_timezone_facts(read_timezone_facts(resolved_paths, gateway)))
            return EXIT_OK
        case "set":
            return set_timezone(
                args.zone,
                paths=resolved_paths,
                gateway=gateway,
                primary_agent_finder=primary_agent_finder or MngrPrimaryAgentFinder(),
                environ=resolved_environ,
            )
        case _:
            raise WorkspaceTimezoneError(f"unknown command {args.command!r}")


if __name__ == "__main__":
    sys.exit(main())
