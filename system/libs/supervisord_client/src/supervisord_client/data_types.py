"""supervisord's own names (its process states and the XML-RPC methods this client calls), and what an update
of its programs did."""

from enum import StrEnum
from typing import NamedTuple


class ProcessState(StrEnum):
    """A supervised program's state, as supervisord names it (supervisor.states.ProcessStates)."""

    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    BACKOFF = "BACKOFF"
    STOPPING = "STOPPING"
    EXITED = "EXITED"
    FATAL = "FATAL"
    UNKNOWN = "UNKNOWN"


class SupervisorMethod(StrEnum):
    """A method of supervisord's ``supervisor`` XML-RPC namespace, by its wire name."""

    GET_ALL_PROCESS_INFO = "getAllProcessInfo"
    GET_PROCESS_INFO = "getProcessInfo"
    START_PROCESS = "startProcess"
    STOP_PROCESS = "stopProcess"
    RELOAD_CONFIG = "reloadConfig"
    ADD_PROCESS_GROUP = "addProcessGroup"
    REMOVE_PROCESS_GROUP = "removeProcessGroup"
    STOP_PROCESS_GROUP = "stopProcessGroup"
    TAIL_PROCESS_STDERR_LOG = "tailProcessStderrLog"


class ProgramsUpdate(NamedTuple):
    """What an update of supervisord's programs from its config files did, by process group."""

    added: tuple[str, ...]
    changed: tuple[str, ...]
    removed: tuple[str, ...]
    # Groups gone from the config that supervisord could not stop, so they were left running.
    not_removed: tuple[str, ...]
