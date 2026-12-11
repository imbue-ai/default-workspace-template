"""The service's view of supervisord, asked over its control socket (the socket is root's, and so is the service)."""

from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from imbue.imbue_common.pure import pure
from screen.errors import SupervisorError
from screen.interfaces import ProgramState
from screen.interfaces import SupervisorInterface
from screen.primitives import STACK_GROUP
from supervisord_client import rpc
from supervisord_client.errors import SupervisorError as SupervisordClientError

# A start or stop of one program is a local socket round trip plus the program's startsecs; a status read is
# instant. Hard timeouts well past both.
_COMMAND_TIMEOUT_SECONDS: Final[float] = 60.0
_STATUS_TIMEOUT_SECONDS: Final[float] = 15.0


@pure
def group_member(program: str) -> str:
    """How supervisord names a program of the stack's group."""
    return f"{STACK_GROUP}:{program}"


class SupervisordSocketClient(SupervisorInterface):
    """Asks supervisord for the group's programs over its control socket."""

    socket_path: Path = Field(
        default_factory=rpc.supervisor_socket_path, frozen=True, description="supervisord's control socket"
    )

    def start_program(self, program: str) -> None:
        try:
            rpc.start_program(
                group_member(program), wait=True, socket_path=self.socket_path, timeout=_COMMAND_TIMEOUT_SECONDS
            )
        except SupervisordClientError as e:
            raise SupervisorError(f"could not start {program}: {e}") from e
        logger.debug("Asked supervisord to start {}", program)

    def stop_program(self, program: str) -> None:
        try:
            rpc.stop_program(
                group_member(program), wait=True, socket_path=self.socket_path, timeout=_COMMAND_TIMEOUT_SECONDS
            )
        except SupervisordClientError as e:
            raise SupervisorError(f"could not stop {program}: {e}") from e
        logger.debug("Asked supervisord to stop {}", program)

    def _info(self, program: str) -> dict[str, object] | None:
        try:
            return rpc.process_info(group_member(program), self.socket_path, _STATUS_TIMEOUT_SECONDS)
        except SupervisordClientError as e:
            logger.debug("Could not ask supervisord about {}: {}", program, e)
            return None

    def program_state(self, program: str) -> ProgramState:
        info = self._info(program)
        statename = info.get("statename") if info is not None else None
        try:
            return ProgramState(statename)
        except ValueError:
            return ProgramState.UNKNOWN

    def program_pid(self, program: str) -> int | None:
        # supervisord reports a pid of 0 for a program that is not running.
        info = self._info(program)
        pid = info.get("pid") if info is not None else None
        return pid if isinstance(pid, int) and pid > 0 else None
