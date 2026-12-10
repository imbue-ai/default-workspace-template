"""supervisord's own names: its process states and the XML-RPC methods this client calls."""

from enum import StrEnum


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
