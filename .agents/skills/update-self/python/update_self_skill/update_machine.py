"""The step of a workspace's update that asks its machine for the doorway the release names.

A release of the template names, in ``system/config/doorway.toml``, the version of the
machine's doorway it was released with. Before the update changes anything in the
workspace, this step reads that file from the release being updated to and asks the
machine, through the workspace's gateway, to run exactly that version. A machine that
does not take it stops the update, so a template and a doorway reach a machine as the
pair that was released together.

The machine decides what it installs (a release Imbue signed that is newer than the one
it runs), so nothing here orders versions or checks where one comes from. What the
machine answers is another program's wording, and a newer machine may say more: a member
this module does not know is ignored, and a word it does not know is shown and never
acted on.

Standard library only, like the rest of the package: the step runs from a staged copy
with the system ``python3``.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import tomllib
import urllib.error
import urllib.request
from typing import Callable, Mapping, NamedTuple

from update_self_skill.update_runtime import ApplyPreconditionError

# Where a release of the template names its doorway version, relative to the repo root.
DOORWAY_CONFIG_PATH = "system/config/doorway.toml"

_VERSION_KEY = "version"

# What the machine takes for a version: a digit, then at most 63 letters, digits, ``.``, ``+``,
# ``~`` and ``-``. A release that names anything else is refused here, without the round trip.
_VERSION_PATTERN = re.compile(r"[0-9][A-Za-z0-9.+~-]{0,63}")

# A stable agent<->gateway contract: the names mngr injects into every agent's environment, and
# the headers the gateway reads. ``system/libs/latchkey_access`` spells the same ones for the
# programs that can import it.
ENV_GATEWAY = "LATCHKEY_GATEWAY"
ENV_GATEWAY_PASSWORD = "LATCHKEY_GATEWAY_PASSWORD"
ENV_GATEWAY_PERMISSIONS_OVERRIDE = "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"
_HEADER_GATEWAY_PASSWORD = "X-Latchkey-Gateway-Password"
_HEADER_GATEWAY_PERMISSIONS_OVERRIDE = "X-Latchkey-Gateway-Permissions-Override"

MACHINE_UPDATE_ROUTE = "/machine/update"

POLL_INTERVAL_SECONDS = 2.0

# How long a machine's gateway has to answer a request at all. Its doorway restarts within
# seconds, and nothing else leaves it unreachable from its own workspace.
REACH_LIMIT_SECONDS = 60.0

# How long a run the machine started has to end.
WAIT_LIMIT_SECONDS = 600.0

_REQUEST_TIMEOUT_SECONDS = 10.0

_STATUS_OK = 200
# What a gateway whose machine does not update itself answers a read of the route. One that
# holds its caller to a policy refuses the request before it routes it, since only a doorway
# that serves the route grants the permission for it; one with no policy in the way finds no
# route.
_STATUSES_OF_A_ROUTE_NOT_SERVED = frozenset({403, 404})
# The machine is installing another version.
_STATUS_UPDATE_IN_PROGRESS = 409

_OUTCOME_UPDATED = "UPDATED"
_OUTCOME_ROLLED_BACK = "ROLLED_BACK"
_OUTCOME_FAILED = "FAILED"
_REASON_NOT_NEWER = "NOT_NEWER"
_REASON_NO_WAY_BACK = "NO_WAY_BACK"
# The reasons of a failed run that ended with the machine's own software as it was. Such a run
# may have installed or upgraded a package that software depends on, so the words below say
# nothing of the machine's other packages.
_REASONS_WITH_SOFTWARE_UNCHANGED = frozenset(
    {
        "REPOSITORY_NOT_REACHED",
        "REPOSITORY_REFUSED",
        "VERSION_NOT_FOUND",
        "INSTALL_FAILED",
    }
)

# How much of the end of the machine's log the run record keeps beside the reason: a client
# shows the record's detail as a note, and the whole of the log under the machine's version
# on the workspace's Updates tab.
RECORDED_LOG_TAIL_MAX_CHARS = 1000

_REFUSAL_TEXT_MAX_CHARS = 300


class MachineUpdateStoppedError(ApplyPreconditionError):
    """The workspace's machine did not take the doorway the release names, so the update stops
    with nothing in the workspace changed; the message is the reason."""


class DoorwayConfigError(Exception):
    """A release's doorway file is neither a version nor none; the message says why."""


def read_doorway_version(config_text: str) -> str | None:
    """The doorway version a release's ``system/config/doorway.toml`` names, or None when it
    names none. ``config_text`` is the file's text, '' for a release that holds no such file."""
    try:
        config = tomllib.loads(config_text)
    except tomllib.TOMLDecodeError as exc:
        raise DoorwayConfigError(
            f"the release's {DOORWAY_CONFIG_PATH} is not valid TOML ({exc})"
        ) from exc
    if _VERSION_KEY not in config:
        return None
    version = config[_VERSION_KEY]
    if not isinstance(version, str) or _VERSION_PATTERN.fullmatch(version) is None:
        raise DoorwayConfigError(
            f"the release's {DOORWAY_CONFIG_PATH} names the version {version!r}, which is "
            "not a version a machine takes"
        )
    return version


class GatewayReply(NamedTuple):
    """What one request to the gateway came to."""

    # None when the request reached nothing: no connection, or no answer on it.
    status: int | None
    # The answer's body, or why nothing was reached.
    text: str


class MachineGateway:
    """The update route of the workspace's machine, on the workspace's gateway, as an agent asks it."""

    def __init__(
        self, base_url: str, password: str, permissions_override: str = ""
    ) -> None:
        self._url = f"{base_url.rstrip('/')}{MACHINE_UPDATE_ROUTE}"
        self._headers = {_HEADER_GATEWAY_PASSWORD: password} if password else {}
        # Forwarded only when set, like every other gateway caller in this repo: a gateway the
        # Imbue Studio app hosts reads it, and a machine's own never injects it.
        if permissions_override:
            self._headers[_HEADER_GATEWAY_PERMISSIONS_OVERRIDE] = permissions_override
        # The environment holds an override exactly when the workspace's gateway is the app's
        # and not one its machine runs: a workspace on the user's own computer, or in a Modal
        # sandbox. Such a workspace has no machine that updates itself, and its gateway answers
        # only while the app runs.
        self.is_hosted_by_app = bool(permissions_override)

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> MachineGateway | None:
        """The gateway ``environ`` names, or None when it names none."""
        base_url = environ.get(ENV_GATEWAY, "").strip()
        if not base_url:
            return None
        return cls(
            base_url,
            environ.get(ENV_GATEWAY_PASSWORD, ""),
            environ.get(ENV_GATEWAY_PERMISSIONS_OVERRIDE, ""),
        )

    def read_update(self) -> GatewayReply:
        """Ask how the machine's update stands."""
        return self._send(urllib.request.Request(self._url, headers=self._headers))

    def start_update(self, channel: str, version: str) -> GatewayReply:
        """Ask the machine to update to ``version``, as ``channel`` lists it."""
        return self._send(
            urllib.request.Request(
                self._url,
                data=json.dumps({"channel": channel, "version": version}).encode(
                    "utf-8"
                ),
                headers={**self._headers, "Content-Type": "application/json"},
                method="POST",
            )
        )

    def _send(self, request: urllib.request.Request) -> GatewayReply:
        try:
            with urllib.request.urlopen(
                request, timeout=_REQUEST_TIMEOUT_SECONDS
            ) as response:
                return GatewayReply(
                    int(response.status), response.read().decode("utf-8", "replace")
                )
        except urllib.error.HTTPError as exc:
            return GatewayReply(int(exc.code), exc.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            return GatewayReply(None, f"{type(exc).__name__}: {exc}")


class MachineRun(NamedTuple):
    """The machine's last run of its updater, as far as this step reads it."""

    target_version: str
    started_at: str
    # None while the run is under way.
    outcome: str | None
    reason: str | None
    log_tail: str


class MachineUpdateState(NamedTuple):
    """How the machine's update stands."""

    installed_version: str
    activity: str
    # None on a machine that never ran one.
    last_run: MachineRun | None


def _text_member(document: Mapping[str, object], name: str) -> str:
    value = document.get(name)
    return value if isinstance(value, str) else ""


def _word_member(document: Mapping[str, object], name: str) -> str | None:
    value = document.get(name)
    return value if isinstance(value, str) and value else None


def parse_machine_update_state(text: str) -> MachineUpdateState | None:
    """The machine's answer, or None for a body that is not its object.

    A member of another type than the answer's own reads as absent.
    """
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if not isinstance(document, dict):
        return None
    run = document.get("last_run")
    return MachineUpdateState(
        installed_version=_text_member(document, "installed_version"),
        activity=_text_member(document, "activity"),
        last_run=MachineRun(
            target_version=_text_member(run, "target_version"),
            started_at=_text_member(run, "started_at"),
            outcome=_word_member(run, "outcome"),
            reason=_word_member(run, "reason"),
            log_tail=_text_member(run, "log_tail"),
        )
        if isinstance(run, dict)
        else None,
    )


class MachineUpdateResult(NamedTuple):
    """How the step ended."""

    # Whether the workspace's update stops here.
    is_stopped: bool
    # What the step did, or why the update stops, in plain words.
    summary: str
    # The end of the machine's log, for an update that stops; '' when the machine gave none.
    log_tail: str = ""


def _went_on(summary: str) -> MachineUpdateResult:
    return MachineUpdateResult(is_stopped=False, summary=summary)


def _stopped(version: str, what: str, log_tail: str = "") -> MachineUpdateResult:
    return MachineUpdateResult(
        is_stopped=True,
        summary=(
            f"This workspace's machine has to run version {version} of its software before "
            f"the workspace's own update, and {what}"
        ),
        log_tail=log_tail,
    )


def _state_in(reply: GatewayReply) -> MachineUpdateState | None:
    """The state ``reply`` answers; None when it answers none."""
    if reply.status != _STATUS_OK:
        return None
    return parse_machine_update_state(reply.text)


def _said(text: str) -> str:
    """The sentence of a refusal's body (``{"error": "<sentence>"}``), or the body as it is."""
    try:
        document = json.loads(text)
    except ValueError:
        return text
    sentence = document.get("error") if isinstance(document, dict) else None
    return sentence if isinstance(sentence, str) else text


def _describe(reply: GatewayReply) -> str:
    """What a reply that answered no state said, short enough to quote."""
    text = " ".join(_said(reply.text).split())[:_REFUSAL_TEXT_MAX_CHARS]
    what = (
        "the request reached nothing"
        if reply.status is None
        else f"HTTP {reply.status}"
    )
    return f"{what}: {text}" if text else what


def _in_minutes(seconds: float) -> str:
    minutes = seconds / 60
    return "1 minute" if minutes == 1 else f"{minutes:g} minutes"


def _ask_until(
    request: Callable[[], GatewayReply],
    is_answer: Callable[[GatewayReply], bool],
    deadline: float,
    now: Callable[[], float],
    sleeper: Callable[[float], None],
) -> GatewayReply:
    """Send ``request`` every ``POLL_INTERVAL_SECONDS`` until ``is_answer`` holds for its reply or
    ``deadline`` passes; the last reply either way."""
    while True:
        reply = request()
        if is_answer(reply) or now() >= deadline:
            return reply
        sleeper(POLL_INTERVAL_SECONDS)


def _is_reached(reply: GatewayReply) -> bool:
    return reply.status is not None


def _run_asked_for(
    state: MachineUpdateState, version: str, run_before_start: MachineRun | None
) -> MachineRun | None:
    """The run for ``version`` that the start asked for or joined, or None while ``state`` names none.

    A start that begins a run is answered before the run has recorded anything, so the machine
    may still name a run for the same version that had ended before the start: that one is not
    the run asked for, and the run's start tells the two apart.
    """
    run = state.last_run
    if run is None or run.target_version != version:
        return None
    is_the_run_that_had_ended = (
        run_before_start is not None
        and run_before_start.outcome is not None
        and run_before_start.target_version == version
        and run_before_start.started_at == run.started_at
    )
    return None if is_the_run_that_had_ended else run


def _what_the_machine_was_left_as(run: MachineRun) -> str:
    """What a run that did not update left on the machine, where its words say; '' where they do not."""
    if run.outcome == _OUTCOME_ROLLED_BACK:
        return " The machine put the version it had back."
    if run.outcome != _OUTCOME_FAILED:
        return ""
    if run.reason == _REASON_NO_WAY_BACK:
        return " The machine could not put the version it had back."
    if run.reason in _REASONS_WITH_SOFTWARE_UNCHANGED:
        return " The machine's software was not changed, and it runs the version it had."
    return ""


def _result_of_run(version: str, run: MachineRun) -> MachineUpdateResult:
    if run.outcome == _OUTCOME_UPDATED:
        return _went_on(
            f"This workspace's machine updated its software to version {version}."
        )
    if run.outcome == _OUTCOME_FAILED and run.reason == _REASON_NOT_NEWER:
        return _went_on(
            f"This workspace's machine runs a later version of its software than {version}, "
            "which the release names, and installed nothing."
        )
    reason = f" ({run.reason})" if run.reason else ""
    return _stopped(
        version,
        f"its update to that version ended {run.outcome}{reason}."
        f"{_what_the_machine_was_left_as(run)}",
        run.log_tail,
    )


def _await_outcome(
    version: str,
    run_before_start: MachineRun | None,
    started: MachineUpdateState,
    gateway: MachineGateway,
    now: Callable[[], float],
    sleeper: Callable[[float], None],
) -> MachineUpdateResult:
    """Read the machine until the run for ``version`` has an outcome, and say what it means for
    the workspace's update. A read that answers no state is expected while the doorway restarts,
    and is tried again."""
    deadline = now() + WAIT_LIMIT_SECONDS
    last_state = started
    # The last read, when it answered no state; None when it answered ``last_state``.
    unanswered: GatewayReply | None = None
    while True:
        run = _run_asked_for(last_state, version, run_before_start)
        if run is not None and run.outcome is not None:
            return _result_of_run(version, run)
        if now() >= deadline:
            break
        sleeper(POLL_INTERVAL_SECONDS)
        reply = gateway.read_update()
        state = _state_in(reply)
        if state is None:
            unanswered = reply
        else:
            last_state, unanswered = state, None
    last_word = (
        f"when last read, its activity was {last_state.activity or 'unnamed'}"
        if unanswered is None
        else f"the last read of it got no answer ({_describe(unanswered)})"
    )
    last_run = last_state.last_run
    return _stopped(
        version,
        f"it reported no outcome for that version in {_in_minutes(WAIT_LIMIT_SECONDS)}; {last_word}.",
        # The log of a run for another version says nothing of this one.
        last_run.log_tail
        if last_run is not None and last_run.target_version == version
        else "",
    )


def _refused_start(
    version: str, reply: GatewayReply, state_before_start: MachineUpdateState
) -> MachineUpdateResult:
    if reply.status != _STATUS_UPDATE_IN_PROGRESS:
        # No run was made, and the log of an earlier one says nothing of why.
        return _stopped(version, f"it did not start that update ({_describe(reply)}).")
    # The run in the way is the one the machine named before the start only while that one
    # was under way: a run that had ended by then is not what the machine is installing.
    run = state_before_start.last_run
    run_in_the_way = run if run is not None and run.outcome is None else None
    other = (
        f"version {run_in_the_way.target_version}"
        if run_in_the_way is not None and run_in_the_way.target_version
        else "another version"
    )
    return _stopped(
        version,
        f"it refused to update to it: it is installing {other} ({_describe(reply)}).",
        run_in_the_way.log_tail if run_in_the_way is not None else "",
    )


def update_machine_to(
    version: str | None,
    channel: str,
    gateway: MachineGateway | None,
    *,
    now: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
) -> MachineUpdateResult:
    """Have the workspace's machine run ``version`` of its doorway, as ``channel`` lists it.

    ``version`` is None for a release that names none, and ``gateway`` for a workspace whose
    environment names none: the step then asks nothing. So does it of a gateway that does not
    serve the route, of the app's own gateway when it does not answer, and of a machine that
    runs the version already. Otherwise it asks the machine to update, waits for that run to
    end, and stops the workspace's update unless the machine updated or runs a later version
    than the one named.

    A request to a machine's gateway that reaches nothing is sent again for
    ``REACH_LIMIT_SECONDS``, as it does while the doorway restarts, and then stops the update.
    A first read or a start that the gateway answers with anything else than how the update
    stands is a failure to ask, and stops the update at once: a missing or wrong password
    (401) among them.
    """
    if version is None:
        return _went_on(
            "The release names no version of the machine's software, so this workspace's "
            "machine was asked for nothing."
        )
    if gateway is None:
        return _went_on(
            f"This workspace's environment names no gateway ({ENV_GATEWAY}), so no machine "
            f"was asked for version {version} of its software."
        )
    # The app's gateway is asked once: one that is not there is an app that is not running,
    # not a restart to wait out.
    reach_limit = 0.0 if gateway.is_hosted_by_app else REACH_LIMIT_SECONDS
    first_read = _ask_until(
        gateway.read_update, _is_reached, now() + reach_limit, now, sleeper
    )
    if first_read.status in _STATUSES_OF_A_ROUTE_NOT_SERVED:
        return _went_on(
            f"This workspace's gateway serves no machine update (HTTP {first_read.status}), so "
            f"its machine does not update itself and was not asked for version {version} of "
            "its software."
        )
    if first_read.status is None and gateway.is_hosted_by_app:
        return _went_on(
            "This workspace's gateway is the Imbue Studio app's, which did not answer "
            f"({_describe(first_read)}). A workspace that app serves has no machine that "
            f"updates itself, so nothing was asked for version {version}."
        )
    if first_read.status is None:
        return _stopped(
            version,
            f"it could not be reached in {_in_minutes(REACH_LIMIT_SECONDS)} "
            f"({_describe(first_read)}).",
        )
    state = _state_in(first_read)
    if state is None:
        return _stopped(
            version,
            f"its gateway did not say which version it runs ({_describe(first_read)}).",
        )
    if state.installed_version == version:
        return _went_on(
            f"This workspace's machine already runs version {version} of its software."
        )
    start = _ask_until(
        lambda: gateway.start_update(channel, version),
        _is_reached,
        now() + reach_limit,
        now,
        sleeper,
    )
    started = _state_in(start)
    if started is None:
        return _refused_start(version, start, state)
    return _await_outcome(version, state.last_run, started, gateway, now, sleeper)


def update_machine_for_release(
    doorway_config: str,
    channel: str,
    gateway: MachineGateway | None,
    *,
    now: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
) -> MachineUpdateResult:
    """Have the workspace's machine run the doorway a release names.

    ``doorway_config`` is the text of the release's ``system/config/doorway.toml``, '' for a
    release that holds none. A file that is neither a version nor none stops the update: what
    the release asks of its machine cannot be told.
    """
    try:
        version = read_doorway_version(doorway_config)
    except DoorwayConfigError as exc:
        return MachineUpdateResult(
            is_stopped=True,
            summary=(
                "The release this workspace is updating to does not say which version of its "
                f"software the workspace's machine has to run: {exc}. The machine was asked for "
                "nothing."
            ),
        )
    return update_machine_to(version, channel, gateway, now=now, sleeper=sleeper)


def stop_detail(reason: str, log_tail: str) -> str:
    """The reason an update stopped at this step as the run record keeps it for the owner: with
    the end of the machine's log, held to a length a client shows as a note."""
    tail = log_tail.strip()[-RECORDED_LOG_TAIL_MAX_CHARS:]
    return f"{reason} The end of the machine's log: {tail}" if tail else reason
